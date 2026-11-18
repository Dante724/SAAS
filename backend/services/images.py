"""One place for decoding untrusted images (security fix wave PR A, owner decision 4).

- Every Pillow decode in the process is capped at IMAGE_MAX_PIXELS (~25 MP): importing this module
  sets Image.MAX_IMAGE_PIXELS and turns Pillow's DecompressionBombWarning into an error, and
  ``open_capped`` checks the header size itself too, so the cap holds whatever the warning filters.
- Decodes run on a worker thread, at most IMAGE_DECODE_CONCURRENCY at once per process
  (``run_decode``), so a burst of big images can neither block the event loop nor exhaust memory.
- A customer's drawn signature (``clean_signature``) is a PNG of at most SIGNATURE_MAX_BYTES and
  SIGNATURE_MAX_W x SIGNATURE_MAX_H / SIGNATURE_MAX_PIXELS, checked from the PNG header before any
  decode, then fully decoded once (a truncated or corrupt file is refused). A plain canvas export
  is kept byte for byte; one carrying text/metadata chunks (or a staff JPEG) is re-saved as a plain
  PNG. The real pads export a canvas PNG of ~10-90 KB, so customers notice nothing.

Imported by main.py (installs the cap at start-up) and by every module that decodes images.
"""
import asyncio
import base64
import binascii
import io
import math
import struct
import warnings
import weakref
from typing import Callable, Optional, Tuple

from PIL import Image

from backend.config import settings

Image.MAX_IMAGE_PIXELS = int(settings.IMAGE_MAX_PIXELS)
warnings.simplefilter("error", Image.DecompressionBombWarning)   # over the cap = an error, everywhere

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
SIGNATURE_ERROR = "We couldn't use that signature. Please clear it and sign again."
# The signed-in staff/API route keeps the input size it already accepted (2,000,000 data-URL
# characters): the Go sheet exports at the device's pixel density and a light-compression export
# of a big signature can pass 200 KB. What it stores is re-compressed, like the public routes.
STAFF_SIGNATURE_MAX_BYTES = 1_500_000

_BOMB = (Image.DecompressionBombWarning, Image.DecompressionBombError)


class ImageTooBig(ValueError):
    """More pixels than IMAGE_MAX_PIXELS: never decoded."""


class BadSignature(ValueError):
    """Not a signature we store (wrong type, too big, unreadable). The message is for logs only;
    customers see SIGNATURE_ERROR."""


def check_pixels(w: int, h: int, cap: Optional[int] = None) -> None:
    cap = int(cap or settings.IMAGE_MAX_PIXELS)
    if w <= 0 or h <= 0 or w * h > cap:
        raise ImageTooBig(f"{w}x{h} is over the {cap} pixel decode limit")


def open_capped(raw: bytes, *, draft_edge: Optional[int] = None) -> Tuple[Image.Image, Tuple[int, int]]:
    """(image, full size) for untrusted bytes, header read only (nothing decoded yet).

    Over the cap raises ImageTooBig, except a JPEG when ``draft_edge`` is given: that one opens at
    the 1/2, 1/4 or 1/8 scale whose long side is still >= draft_edge (the JPEG decoder scales while
    decoding), so a 48 MP phone photo decodes as ~3-12 MP and is still shrunk, never refused."""
    try:
        img = Image.open(io.BytesIO(raw))
        check_pixels(*img.size)
        return img, img.size
    except _BOMB + (ImageTooBig,):
        if not draft_edge or not raw.startswith(JPEG_MAGIC):
            raise ImageTooBig("over the decode limit")
    from PIL import JpegImagePlugin
    # Image.open's own size check would refuse it before draft() can lower the scale; the
    # decoded size is checked right after instead.
    img = JpegImagePlugin.JpegImageFile(io.BytesIO(raw))
    full = img.size
    long_side = max(full)
    img.draft(None, (max(1, full[0] * draft_edge // long_side), max(1, full[1] * draft_edge // long_side)))
    check_pixels(*img.size)
    return img, full


# ── one decode at a time per slot, off the event loop ───────────────────────────────────────
# One semaphore per event loop: an asyncio primitive belongs to the loop that first waits on it.
_SEMS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = weakref.WeakKeyDictionary()


def _sem() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _SEMS.get(loop)
    if sem is None:
        sem = _SEMS[loop] = asyncio.Semaphore(max(1, int(settings.IMAGE_DECODE_CONCURRENCY)))
    return sem


async def run_decode(fn: Callable, *args):
    """fn(*args) on a worker thread, at most IMAGE_DECODE_CONCURRENCY at once in this process."""
    async with _sem():
        return await asyncio.to_thread(fn, *args)


# ── signatures ──────────────────────────────────────────────────────────────────────────────

def _split(value: str, allow_jpeg: bool) -> Tuple[str, str]:
    for mime in (("image/png", "image/jpeg") if allow_jpeg else ("image/png",)):
        prefix = f"data:{mime};base64,"
        if value.startswith(prefix):
            return mime, value[len(prefix):]
    raise BadSignature("not a PNG data URL")


def _b64(payload: str, max_bytes: int) -> bytes:
    if len(payload) > math.ceil(max_bytes * 4 / 3) + 4:   # cheap: from the length, before decoding
        raise BadSignature("too large")
    payload += "=" * (-len(payload) % 4)
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as e:
        raise BadSignature("not base64") from e
    if len(raw) > max_bytes:
        raise BadSignature("too large")
    return raw


def png_size(raw: bytes) -> Tuple[int, int]:
    """Width and height from the PNG IHDR chunk: no decoding."""
    if len(raw) < 24 or not raw.startswith(PNG_MAGIC) or raw[12:16] != b"IHDR":
        raise BadSignature("not a PNG")
    return struct.unpack(">II", raw[16:24])


# Chunks a canvas export (or any plain PNG) carries: pixels and how to show them, nothing else.
_PLAIN_CHUNKS = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"sRGB", b"gAMA", b"cHRM", b"pHYs", b"sBIT", b"bKGD"}


def _png_is_plain(raw: bytes) -> bool:
    """Only image-data chunks (no text, metadata or private chunks), well-formed to the IEND."""
    pos = 8
    while pos + 8 <= len(raw):
        n, kind = struct.unpack(">I4s", raw[pos:pos + 8])
        if kind not in _PLAIN_CHUNKS:
            return False
        pos += 12 + n
        if kind == b"IEND":
            return pos == len(raw)
    return False


def _in_box(w: int, h: int) -> bool:
    return (0 < w <= settings.SIGNATURE_MAX_W and 0 < h <= settings.SIGNATURE_MAX_H
            and w * h <= settings.SIGNATURE_MAX_PIXELS)


def _plain_mode(img: Image.Image) -> Image.Image:
    """The ink as drawn: grey or colour, with its transparency; never palette or 16-bit."""
    if img.mode in ("1", "L", "LA", "RGB", "RGBA"):
        return img
    if img.mode == "P" and "transparency" not in img.info:
        return img.convert("RGB")
    return img.convert("RGBA")


def clean_signature_sync(value: str, *, staff: bool = False) -> str:
    """A safe, plain PNG data URL for a drawn signature, or BadSignature.

    Public pads (``staff=False``): PNG only, <= SIGNATURE_MAX_BYTES, inside the signature box
    (refused from the header, before decoding). The signed-in staff/API route (``staff=True``) also
    takes a JPEG (stored as PNG) and keeps its 2 MB input; an image bigger than the box but under the
    decode cap is scaled down to fit instead of refused, so no API client breaks."""
    if not isinstance(value, str):
        raise BadSignature("not a string")
    mime, payload = _split(value, allow_jpeg=staff)
    raw = _b64(payload, STAFF_SIGNATURE_MAX_BYTES if staff else int(settings.SIGNATURE_MAX_BYTES))
    if mime == "image/png":
        w, h = png_size(raw)
    else:
        if not raw.startswith(JPEG_MAGIC):
            raise BadSignature("not a JPEG")
        try:
            w, h = Image.open(io.BytesIO(raw)).size   # header only
        except Exception as e:  # noqa: BLE001 — anything unreadable is just "not a signature"
            raise BadSignature("unreadable") from e
    scale = 1.0
    if not _in_box(w, h):
        if not staff:
            raise BadSignature(f"{w}x{h} is outside the signature box")
        try:
            check_pixels(w, h)
        except ImageTooBig as e:
            raise BadSignature(str(e)) from e
        scale = min(settings.SIGNATURE_MAX_W / w, settings.SIGNATURE_MAX_H / h,
                    math.sqrt(settings.SIGNATURE_MAX_PIXELS / (w * h)))
    try:
        img = Image.open(io.BytesIO(raw))
        if img.format != ("PNG" if mime == "image/png" else "JPEG") or img.size != (w, h):
            raise BadSignature("not what it says it is")
        img.load()
        if mime == "image/png" and scale >= 1 and _png_is_plain(raw):
            # A clean canvas export (every real pad): stored byte for byte, exactly as today
            return "data:image/png;base64," + base64.b64encode(raw).decode()
        img = _plain_mode(img)
        if scale < 1:
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "PNG", icc_profile=None)   # no pnginfo: text, metadata and profile chunks are dropped
    except BadSignature:
        raise
    except Exception as e:  # noqa: BLE001 — truncated / corrupt / a decoder error
        raise BadSignature("unreadable") from e
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


async def clean_signature(value: str, *, staff: bool = False) -> str:
    return await run_decode(lambda: clean_signature_sync(value, staff=staff))


def signature_is_safe(value: Optional[str]) -> bool:
    """Is a STORED signature small enough to decode (a certificate draws it)? Header only. A row
    saved before the signature checks existed may be a bomb: it is shown as "on file", never drawn."""
    if not value:
        return False
    try:
        mime, payload = _split(value, allow_jpeg=True)
        if mime == "image/png":
            head = payload[:32]
            w, h = png_size(base64.b64decode(head + "=" * (-len(head) % 4)))
        else:
            raw = _b64(payload, STAFF_SIGNATURE_MAX_BYTES)
            w, h = Image.open(io.BytesIO(raw)).size
        return _in_box(w, h)
    except Exception:  # noqa: BLE001 — unknown = not safe to decode
        return False

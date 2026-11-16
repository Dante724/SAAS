"""Test images: realistic signature-pad PNGs and crafted decompression bombs (security fix wave, PR A).

The real pads all export ``canvas.toDataURL("image/png")``:
  - components/SignaturePad.tsx       offsetWidth (default 420) x 180, transparent, ink #14213f-ish, 2.2 px
  - public/PublicTrack.tsx            offsetWidth (page max 640) x 150, transparent
  - public/PublicCheckin.tsx          offsetWidth (default 320) x 120, transparent
  - go/components/SignatureSheet.tsx  CSS box x devicePixelRatio, white fill; the box is at most
                                      767 CSS px wide (full width below md, 672 px above) and
                                      min(46vh, 22rem) = 352 CSS px high, so ~2300 x 1056 at DPR 3.
``canvas_signature`` draws a cursive-like name and an underline flourish the same way (antialiased
strokes, round joins) at those sizes.
"""
import base64
import io
import math
import struct
import zlib

from PIL import Image, ImageDraw

INK = (20, 33, 63, 255)


def png_bomb(w: int, h: int) -> bytes:
    """A tiny PNG whose header claims w x h 1-bit pixels (all zero): ~20 KB that decodes to GBs."""
    row = b"\x00" + b"\x00" * ((w + 7) // 8)
    raw = zlib.compress(row * h, 9)

    def ch(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 1, 0, 0, 0, 0))
            + ch(b"IDAT", raw) + ch(b"IEND", b""))


def data_url(raw: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64," + base64.b64encode(raw).decode()


def canvas_signature_png(w: int, h: int, *, white: bool = False, line: float = 2.2, loops: int = 6,
                         text_chunk: bytes | None = None) -> bytes:
    """An ink signature as a browser canvas exports it (RGBA PNG)."""
    s = 2   # draw at 2x and downsample: antialiased edges like a canvas stroke
    img = Image.new("RGBA", (w * s, h * s), (255, 255, 255, 255) if white else (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pts = []
    n = 600
    for i in range(n):
        t = i / (n - 1)
        x = (0.12 + 0.70 * t) * w * s + math.sin(t * loops * 2 * math.pi) * 0.03 * w * s
        y = ((0.55 - 0.22 * abs(math.sin(t * loops * math.pi))) * h * s
             + math.cos(t * loops * 2 * math.pi) * 0.08 * h * s)
        pts.append((x, y))
    width = max(1, int(line * s))
    d.line(pts, fill=INK, width=width, joint="curve")
    d.line([(0.10 * w * s, 0.78 * h * s), (0.5 * w * s, 0.74 * h * s), (0.88 * w * s, 0.80 * h * s)],
           fill=INK, width=width, joint="curve")
    img = img.resize((w, h), Image.LANCZOS)
    buf = io.BytesIO()
    if text_chunk is not None:
        from PIL.PngImagePlugin import PngInfo
        info = PngInfo()
        info.add_text("Comment", text_chunk.decode("latin-1"))
        img.save(buf, "PNG", pnginfo=info)
    else:
        img.save(buf, "PNG")
    return buf.getvalue()


def canvas_signature(w: int, h: int, **kw) -> str:
    return data_url(canvas_signature_png(w, h, **kw))


# The sizes the shipped pads produce (see the module docstring).
REAL_SIGNATURE_PNG = canvas_signature(600, 150)                       # track page / portal
PAD_SIZES = {
    "staff_pad_420x180": dict(w=420, h=180),
    "staff_pad_wide_960x180": dict(w=960, h=180),
    "track_640x150": dict(w=640, h=150),
    "checkin_320x120": dict(w=320, h=120),
    "checkin_640x120": dict(w=640, h=120),
    "go_phone_dpr3_1290x1056": dict(w=1290, h=1056, white=True, line=7.8),
    "go_tablet_dpr2_1344x704": dict(w=1344, h=704, white=True, line=5.2),
    "go_worst_dpr3_2301x1056": dict(w=2301, h=1056, white=True, line=7.8),
}
# The public pads (track, portal, check-in) export at CSS size, never x devicePixelRatio.
PUBLIC_PAD_SIZES = {k: v for k, v in PAD_SIZES.items() if not k.startswith("go_")}


def photo_jpeg(w: int, h: int, quality: int = 70) -> bytes:
    """A camera-like JPEG (a smooth gradient with some texture) of w x h."""
    small = Image.new("RGB", (64, 48))
    px = small.load()
    for y in range(48):
        for x in range(64):
            px[x, y] = ((x * 4) % 256, (y * 5) % 256, ((x + y) * 3) % 256)
    img = small.resize((w, h), Image.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()

"""Employee photos (owner, 22 Dec 2026; like Orderry's personal avatar).

A person sets or removes their own photo. It is cropped to a centred square, shrunk to SIZE px,
turned upright and re-encoded as JPEG (which drops camera data such as GPS), then kept in the media
store. Teammates read every photo of their shop in one call as small data URLs, so a list of jobs
never fetches one picture per row.
"""
import base64
import io
from sqlalchemy import select

from backend.models import Employee, MediaBlob
from backend.services import images, media

SIZE = 256
ACCEPTED = {"image/jpeg", "image/jpg", "image/pjpeg", "image/png", "image/webp"}


class NotAPicture(ValueError):
    pass


def square_thumb(raw: bytes) -> bytes:
    """A JPEG, SIZE x SIZE, of the centre of the picture. Raises NotAPicture if it can't be read."""
    from PIL import Image, ImageOps
    try:
        img, _ = images.open_capped(raw, draft_edge=SIZE * 2)
        with img:
            if img.format not in ("JPEG", "PNG", "WEBP"):
                raise NotAPicture("Use a JPEG, PNG or WebP photo.")
            img = ImageOps.exif_transpose(img)
            img = ImageOps.fit(img.convert("RGB"), (SIZE, SIZE), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=85, optimize=True)
            return buf.getvalue()
    except NotAPicture:
        raise
    except Exception as e:  # noqa: BLE001 — anything Pillow can't open is not a photo we keep
        raise NotAPicture("That file isn't a photo we can read.") from e


async def set_photo(db, emp: Employee, payload: str) -> MediaBlob:
    media.check_size(payload)
    raw, mime = await media.decode(payload)
    if (mime or "").lower() not in ACCEPTED:
        raise NotAPicture("Use a JPEG, PNG or WebP photo.")
    thumb = await images.run_decode(square_thumb, raw)
    blob = await media.store(db, emp.org_id, "data:image/jpeg;base64," + base64.b64encode(thumb).decode(),
                             name="photo.jpg", mime="image/jpeg")
    await _erase(db, emp)
    emp.avatar_blob_id = blob.id
    return blob


async def remove_photo(db, emp: Employee) -> None:
    await _erase(db, emp)
    emp.avatar_blob_id = None


async def _erase(db, emp: Employee) -> None:
    if not emp.avatar_blob_id:
        return
    old = (await db.execute(select(MediaBlob).where(
        MediaBlob.id == emp.avatar_blob_id, MediaBlob.org_id == emp.org_id))).scalar_one_or_none()
    if old:
        await media.erase(db, [old])


async def shop_photos(db, org_id: str) -> dict[str, str]:
    """{employee_id: data URL} for everyone in this shop who has a photo."""
    rows = (await db.execute(select(Employee.id, MediaBlob).join(
        MediaBlob, MediaBlob.id == Employee.avatar_blob_id).where(
        Employee.org_id == org_id, MediaBlob.org_id == org_id))).all()
    out: dict[str, str] = {}
    for emp_id, blob in rows:
        if not blob.size_bytes:
            continue
        try:
            raw, mime = await media.load(blob)
        except Exception:  # noqa: BLE001 — a missing file shows initials, never breaks the list
            continue
        out[emp_id] = f"data:{mime or 'image/jpeg'};base64," + base64.b64encode(raw).decode()
    return out

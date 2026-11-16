"""Security fix wave, PR A: one decode cap for every untrusted image (owner decision 4: ~25 MP).

Owner rule: normal phone photos (12-48 MP) must keep uploading. Over the cap the photo safety net
keeps the original instead of failing, and a big JPEG is still shrunk (decoded at 1/2 or 1/4 scale).
"""
import asyncio
import io
import time

import pytest
from PIL import Image

from backend.tests._images import data_url, photo_jpeg


def _png(w, h) -> bytes:
    buf = io.BytesIO()
    Image.new("L", (w, h), 200).save(buf, "PNG", compress_level=1)
    return buf.getvalue()


@pytest.fixture(scope="module")
def jpeg_48mp() -> bytes:
    return photo_jpeg(8000, 6000)


def test_pillow_global_cap():
    from backend.config import settings
    from backend.services import images  # noqa: F401 — installs the cap
    assert settings.IMAGE_MAX_PIXELS == 25_000_000
    assert Image.MAX_IMAGE_PIXELS == 25_000_000
    with pytest.raises((Image.DecompressionBombWarning, Image.DecompressionBombError)):
        Image.open(io.BytesIO(_png(6000, 5000))).load()


def test_shrink_keeps_an_over_cap_png_as_sent():
    from backend.services.media import shrink_image
    raw = _png(6000, 5000)              # 30 MP
    t = time.perf_counter()
    out, mime = shrink_image(raw, "image/png")
    assert out is raw and mime == "image/png"
    assert time.perf_counter() - t < 0.5


def test_shrink_still_shrinks_normal_photos():
    from backend.services.media import shrink_image
    raw = photo_jpeg(5000, 4000)        # 20 MP
    out, mime = shrink_image(raw, "image/jpeg")
    assert out is not raw and mime == "image/jpeg"
    assert max(Image.open(io.BytesIO(out)).size) == 2000


def test_shrink_still_shrinks_a_48mp_phone_photo(jpeg_48mp):
    from backend.services.media import shrink_image
    out, mime = shrink_image(jpeg_48mp, "image/jpeg")
    assert out is not jpeg_48mp and mime == "image/jpeg"
    assert Image.open(io.BytesIO(out)).size == (2000, 1500)


async def test_48mp_photo_is_stored(db, jpeg_48mp):
    from backend.models import Organisation
    from backend.services import media
    org = Organisation(name="Photo Co")
    db.add(org)
    await db.commit()
    blob = await media.store(db, org.id, data_url(jpeg_48mp, "image/jpeg"), name="phone.jpg")
    await db.commit()
    assert blob.id and blob.mime == "image/jpeg"
    assert blob.size_bytes < len(jpeg_48mp)


async def test_decode_concurrency(monkeypatch):
    from backend.config import settings
    from backend.services import images
    assert settings.IMAGE_DECODE_CONCURRENCY == 2
    running, peak = [0], [0]

    def work(_):
        running[0] += 1
        peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        running[0] -= 1
        return 1
    assert sum(await asyncio.gather(*(images.run_decode(work, i) for i in range(6)))) == 6
    assert peak[0] <= 2


async def test_media_shrink_goes_through_the_decode_limit(monkeypatch):
    from backend.services import images, media
    seen = []
    real = images.run_decode

    async def spy(fn, *a):
        seen.append(fn.__name__)
        return await real(fn, *a)
    monkeypatch.setattr(images, "run_decode", spy)
    await media.shrink_data_url(data_url(photo_jpeg(3000, 2000), "image/jpeg"))
    assert seen == ["shrink_image"]


def test_catalog_thumb_bomb_safe(jpeg_48mp):
    import base64

    from backend.routers.catalog_products import _make_thumb
    t = time.perf_counter()
    assert _make_thumb("data:image/png;base64," + base64.b64encode(_png(6000, 5000)).decode()) is None
    assert time.perf_counter() - t < 0.5
    thumb = _make_thumb(data_url(jpeg_48mp, "image/jpeg"))
    assert thumb and thumb.startswith("data:image/jpeg;base64,")

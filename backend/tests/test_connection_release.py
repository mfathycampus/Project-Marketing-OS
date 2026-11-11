"""A page full of images on a phone must not hold every database connection while the bytes travel."""
import io
import re
import uuid
from pathlib import Path

from PIL import Image

from app.config import settings
from app.observability import route_of
from tests.test_publishing import approved  # noqa: F401  (fixture)


def test_every_endpoint_releases_its_session_when_it_returns():
    """FastAPI's default keeps a yield dependency open until the response is fully sent (slow on mobile).
    Pages load many images at once, so 15 slow transfers exhausted the pool and the rest timed out."""
    app_dir = Path(__file__).resolve().parents[1] / "app"
    late = [f"{p.name}:{n}" for p in app_dir.rglob("*.py") for n, line in enumerate(p.read_text().splitlines(), 1)
            if re.search(r"Depends\(get_session\)", line)]
    assert late == [], f"use Depends(get_session, scope=\"function\"): {late}"


def test_design_image_is_streamed_with_etag(client, approved, session, monkeypatch, tmp_path):  # noqa: F811
    from app.models import DesignAsset

    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    _, body = approved
    iid = uuid.UUID(body["items"][0]["id"])
    asset = session.query(DesignAsset).filter_by(content_item_id=iid).one()
    buf = io.BytesIO()
    Image.new("RGB", (40, 50), "teal").save(buf, "PNG")
    (tmp_path / asset.storage_key).write_bytes(buf.getvalue())
    first = client.get(f"/api/v1/content-items/{iid}/design/image")
    assert first.status_code == 200 and first.headers["content-type"] == "image/png" and first.headers.get("etag")
    again = client.get(f"/api/v1/content-items/{iid}/design/image", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304  # a revisit costs nothing
    jpeg = client.get(f"/api/v1/content-items/{iid}/design/image", params={"format": "jpeg"})
    assert jpeg.status_code == 200 and jpeg.content[:2] == b"\xff\xd8"


def test_same_error_on_many_items_is_one_error():
    a = route_of("/api/v1/content-items/1f6bd664-6106-4143-a588-7e9a2f4ae2b7/design/image")
    b = route_of("/api/v1/content-items/a8cfaa96-7c08-4501-b787-2c46523d890c/design/image")
    assert a == b == "/api/v1/content-items/{id}/design/image"

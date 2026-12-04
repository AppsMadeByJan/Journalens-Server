from app.config import get_settings


def test_media_requires_auth(client):
    r = client.get("/api/media/thumbnails/whatever.jpg")
    assert r.status_code == 401


def test_media_serves_existing_file(authed_client):
    settings = get_settings()
    settings.thumbnails_dir.mkdir(parents=True, exist_ok=True)
    target = settings.thumbnails_dir / "test-media.jpg"
    target.write_bytes(b"\xff\xd8\xff fake jpeg bytes")

    r = authed_client.get("/api/media/thumbnails/test-media.jpg")
    assert r.status_code == 200
    assert r.content == b"\xff\xd8\xff fake jpeg bytes"

    target.unlink()


def test_media_404_for_missing_file(authed_client):
    r = authed_client.get("/api/media/thumbnails/does-not-exist.jpg")
    assert r.status_code == 404


def test_media_rejects_path_traversal(authed_client):
    r = authed_client.get("/api/media/..%2F..%2F..%2Fetc%2Fpasswd")
    assert r.status_code in (404, 400)

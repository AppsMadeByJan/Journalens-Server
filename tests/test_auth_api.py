from app.config import get_settings
from tests.factories import make_jpeg_bytes


def test_login_success_sets_httponly_cookie(bootstrapped_client):
    settings = get_settings()
    r = bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})
    assert r.status_code == 200
    assert r.json()["username"] == "admin"
    cookie = next(c for c in bootstrapped_client.cookies.jar if c.name == settings.jwt_cookie_name)
    assert cookie.value
    # httpOnly cookies aren't exposed via the JS-facing `Set-Cookie` attrs dict on the jar,
    # but requests/httpx does record them — check the response header directly instead.
    set_cookie_header = r.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie_header
    assert "samesite=strict" in set_cookie_header


def test_login_wrong_password_rejected(bootstrapped_client):
    r = bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
    assert r.status_code == 401


def test_login_unknown_user_rejected(bootstrapped_client):
    r = bootstrapped_client.post("/api/auth/login", json={"username": "ghost", "password": "whatever"})
    assert r.status_code == 401


def test_me_requires_authentication(bootstrapped_client):
    r = bootstrapped_client.get("/api/auth/me")
    assert r.status_code == 401


def test_me_returns_user_after_login(bootstrapped_client):
    bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})
    r = bootstrapped_client.get("/api/auth/me")
    assert r.status_code == 200
    assert r.json()["username"] == "admin"


def test_logout_clears_session(bootstrapped_client):
    bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})
    assert bootstrapped_client.get("/api/auth/me").status_code == 200

    bootstrapped_client.post("/api/auth/logout")
    assert bootstrapped_client.get("/api/auth/me").status_code == 401


def test_change_password_requires_correct_current_password(bootstrapped_client):
    bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})
    r = bootstrapped_client.post(
        "/api/auth/change-password", json={"current_password": "wrong", "new_password": "brand-new-password"}
    )
    assert r.status_code == 401


def test_change_password_then_login_with_new_password(bootstrapped_client):
    bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})
    r = bootstrapped_client.post(
        "/api/auth/change-password",
        json={"current_password": "test-admin-password", "new_password": "brand-new-password"},
    )
    assert r.status_code == 200

    bootstrapped_client.post("/api/auth/logout")
    r = bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "brand-new-password"})
    assert r.status_code == 200
    # old password no longer works
    bootstrapped_client.post("/api/auth/logout")
    r = bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})
    assert r.status_code == 401


def test_login_is_rate_limited(bootstrapped_client):
    settings = get_settings()
    limit = int(settings.login_rate_limit.split("/")[0])
    for _ in range(limit):
        r = bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
        assert r.status_code == 401
    # one more than the allowed number of attempts in the window -> 429
    r = bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
    assert r.status_code == 429


def test_password_hash_is_never_returned(bootstrapped_client):
    bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})
    r = bootstrapped_client.get("/api/auth/me")
    assert "password" not in r.text.lower()


def test_upload_avatar_sets_avatar_path_and_serves_via_media(bootstrapped_client):
    bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})

    r = bootstrapped_client.post(
        "/api/auth/avatar", files={"file": ("me.jpg", make_jpeg_bytes(), "image/jpeg")}
    )
    assert r.status_code == 200
    avatar_path = r.json()["avatar_path"]
    assert avatar_path is not None

    r = bootstrapped_client.get("/api/auth/me")
    assert r.json()["avatar_path"] == avatar_path

    r = bootstrapped_client.get(f"/api/media/{avatar_path}")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"


def test_upload_avatar_rejects_non_image(bootstrapped_client):
    bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})
    r = bootstrapped_client.post(
        "/api/auth/avatar", files={"file": ("me.txt", b"not an image", "text/plain")}
    )
    assert r.status_code == 422


def test_delete_avatar_clears_avatar_path(bootstrapped_client):
    bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})
    bootstrapped_client.post("/api/auth/avatar", files={"file": ("me.jpg", make_jpeg_bytes(), "image/jpeg")})

    r = bootstrapped_client.delete("/api/auth/avatar")
    assert r.status_code == 200
    assert r.json()["avatar_path"] is None

    assert bootstrapped_client.get("/api/auth/me").json()["avatar_path"] is None

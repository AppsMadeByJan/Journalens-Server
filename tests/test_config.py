from app.config import Settings


def test_jwt_secret_is_generated_once_and_kept(tmp_path, monkeypatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)

    first = Settings(data_dir=tmp_path, _env_file=None)
    second = Settings(data_dir=tmp_path, _env_file=None)

    assert len(first.jwt_secret) == 64
    assert second.jwt_secret == first.jwt_secret
    assert (tmp_path / "jwt_secret").stat().st_mode & 0o077 == 0


def test_photon_url_loses_its_trailing_slash(tmp_path):
    settings = Settings(data_dir=tmp_path, jwt_secret="x" * 32, photon_url=" https://photon.example/ ", _env_file=None)

    assert settings.photon_url == "https://photon.example"

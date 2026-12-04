"""
App configuration, loaded from environment variables (see docker-compose.yaml).

One pydantic-settings object, so every module reads `get_settings()` instead of
os.environ directly.
"""
import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- login ---
    admin_username: str = "admin"
    admin_password: str | None = Field(
        default=None,
        description="Only used to create the user on the very first start. Change it in the app afterwards.",
    )
    jwt_secret: str = Field(
        default="", description="Signs the session cookie. Generated and kept in DATA_DIR when left empty."
    )
    jwt_cookie_name: str = "journal_session"
    jwt_expires_minutes: int = 60 * 24 * 30  # 30 days — personal single-user server
    cookie_secure: bool = True  # set to false only when the app connects over plain http

    # --- storage ---
    data_dir: Path = Path("/data")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "journal.sqlite3"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def originals_dir(self) -> Path:
        return self.media_dir / "originals"

    @property
    def web_dir(self) -> Path:
        return self.media_dir / "web"

    @property
    def thumbnails_dir(self) -> Path:
        return self.media_dir / "thumbnails"

    @property
    def avatars_dir(self) -> Path:
        return self.media_dir / "avatars"

    @property
    def import_staging_dir(self) -> Path:
        return self.data_dir / "import-staging"

    @property
    def import_data_dir(self) -> Path:
        """JSON-only import: the user puts a Day One export's `photos/` folder
        here beforehand, so a library of many GB never goes over HTTP. See
        DirectoryPhotoSource in app/services/dayone_import.py."""
        return self.data_dir / "import-data"

    # --- geocoding: a Photon server, public or your own. Empty = no place names. ---
    photon_url: str = ""

    @field_validator("photon_url")
    @classmethod
    def _trim_photon_url(cls, value: str) -> str:
        return value.strip().rstrip("/")

    # --- used when neither the app nor a photo's EXIF supplies a timezone ---
    default_timezone: str = "Europe/Amsterdam"

    # --- rate limiting ---
    login_rate_limit: str = "5/minute"

    @model_validator(mode="after")
    def _ensure_jwt_secret(self) -> "Settings":
        if self.jwt_secret:
            return self
        path = self.data_dir / "jwt_secret"
        if not path.exists():
            self.data_dir.mkdir(parents=True, exist_ok=True)
            path.touch(mode=0o600)
            path.write_text(secrets.token_hex(32))
        self.jwt_secret = path.read_text().strip()
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

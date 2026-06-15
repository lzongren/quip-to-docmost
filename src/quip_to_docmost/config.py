"""Runtime configuration, loaded from environment variables and an optional .env file."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigError(RuntimeError):
    """Raised when required configuration is missing."""


class Settings(BaseSettings):
    """Application settings.

    Values are read (case-insensitively) from environment variables, falling back
    to a local ``.env`` file. See ``.env.example`` for the full list.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Quip (source) ---
    quip_token: str = ""
    quip_base_url: str = "https://platform.quip.com/1"
    quip_requests_per_minute: int = Field(default=40, ge=1, le=50)

    # --- Docmost (destination) ---
    docmost_base_url: str = ""
    docmost_email: str = ""
    docmost_password: str = ""

    # --- Migration behaviour ---
    export_dir: Path = Path("export")
    request_timeout: float = 60.0
    max_retries: int = Field(default=5, ge=0)
    log_level: str = "INFO"

    @property
    def quip_api_base(self) -> str:
        """Quip API base, without a trailing slash (e.g. ``https://platform.quip.com/1``)."""
        return self.quip_base_url.rstrip("/")

    @property
    def docmost_api_base(self) -> str:
        """Docmost API base including the ``/api`` prefix used by every endpoint."""
        return self.docmost_base_url.rstrip("/").removesuffix("/api") + "/api"

    def require_quip(self) -> None:
        if not self.quip_token:
            raise ConfigError(
                "QUIP_TOKEN is not set. Generate a token at https://quip.com/dev/token "
                "and add it to your .env file."
            )

    def require_docmost(self) -> None:
        missing = [
            name
            for name, value in (
                ("DOCMOST_BASE_URL", self.docmost_base_url),
                ("DOCMOST_EMAIL", self.docmost_email),
                ("DOCMOST_PASSWORD", self.docmost_password),
            )
            if not value
        ]
        if missing:
            raise ConfigError(
                "Missing Docmost configuration: " + ", ".join(missing) + ". See .env.example."
            )


def load_settings() -> Settings:
    return Settings()

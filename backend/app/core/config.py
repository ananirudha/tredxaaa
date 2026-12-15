"""Application settings, read from environment variables (see backend/.env.example)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    # Calendar used for "this month" and "arriving soon" on the dashboard.
    business_timezone: str = "Asia/Dhaka"
    app_base_url: str = "http://localhost:8443"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:8443"])

    database_url: str = "postgresql+psycopg://tradexa:tradexa@localhost:5432/tradexa"

    jwt_secret: str = Field(default="", description="Signs access tokens. Required outside development.")
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    refresh_cookie_name: str = "tradexa_refresh"
    password_reset_minutes: int = 30
    invitation_days: int = 7

    google_client_id: str | None = None

    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    mail_from: str | None = None

    # Document storage. "local" keeps files on disk (development); "s3" uses any S3-compatible bucket.
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_path: str = "./var/storage"
    storage_endpoint: str | None = None
    storage_bucket: str | None = None
    storage_access_key: str | None = None
    storage_secret_key: str | None = None
    storage_region: str | None = None
    download_link_seconds: int = 300
    max_upload_mb: int = 20
    max_files_per_upload: int = 10

    # AI document processing. Off until a key is set; even then it runs only with the company's consent.
    anthropic_api_key: str | None = None
    ai_model: str = "claude-opus-5-5"
    ai_max_attempts: int = 3
    ai_request_timeout_seconds: int = 300

    login_rate_limit: int = 10
    login_rate_window_seconds: int = 900

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip().startswith("["):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @property
    def ai_configured(self) -> bool:
        return bool(self.anthropic_api_key)

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def cookie_secure(self) -> bool:
        return self.app_base_url.startswith("https://")

    def signing_secret(self) -> str:
        if self.jwt_secret:
            return self.jwt_secret
        if self.app_env == "production":
            raise RuntimeError("JWT_SECRET must be set in production.")
        # Development/test only: a fixed, clearly non-secret value so local tokens survive reloads.
        return "dev-only-insecure-jwt-secret-change-me"


@lru_cache
def get_settings() -> Settings:
    return Settings()

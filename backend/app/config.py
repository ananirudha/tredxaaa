"""Application settings, loaded from environment variables and backend/.env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent

MIN_SECRET_BYTES = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ENV: Literal["development", "test", "production"] = "development"
    APP_VERSION: str = "0.1.0"

    DATABASE_URL: str = "postgresql+asyncpg://tradexa:tradexa@localhost:5432/tradexa"
    TEST_DATABASE_URL: str = "postgresql+asyncpg://tradexa:tradexa@localhost:5432/tradexa_test"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 10

    JWT_SECRET: SecretStr
    JWT_ALGORITHM: Literal["HS256"] = "HS256"
    ACCESS_TOKEN_MINUTES: int = 15
    REFRESH_TOKEN_DAYS: int = 30
    REFRESH_TOKEN_SHORT_DAYS: int = 1
    EMAIL_VERIFICATION_TOKEN_MINUTES: int = 15

    OTP_HMAC_KEY: SecretStr
    OTP_TTL_MINUTES: int = 10
    OTP_MAX_ATTEMPTS: int = 5
    OTP_RESEND_COOLDOWN_SECONDS: int = 60

    LOGIN_MAX_FAILURES: int = 5
    LOGIN_LOCK_MINUTES: int = 15

    FRONTEND_ORIGIN: str = "http://localhost:8443"

    SMTP_HOST: str = "localhost"
    SMTP_PORT: int = 1025
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: SecretStr | None = None
    SMTP_STARTTLS: bool = False
    MAIL_FROM: str = "Tradexa <no-reply@tradexa.local>"

    GOOGLE_CLIENT_ID: str = ""

    UPLOAD_DIR: Path = BACKEND_DIR / "uploads"
    MAX_PHOTO_BYTES: int = 1024 * 1024
    MAX_BODY_BYTES: int = 2 * 1024 * 1024

    RATE_LIMIT_ENABLED: bool = True
    # Use a shared store (for example redis://redis:6379) when running several API workers.
    RATE_LIMIT_STORAGE_URI: str = "memory://"

    SEED_ADMIN_EMAIL: str | None = None
    SEED_ADMIN_PASSWORD: SecretStr | None = None
    SEED_DEVELOPER_EMAIL: str = "developer@tradexa.local"
    SEED_DEVELOPER_PASSWORD: SecretStr | None = None

    LOG_LEVEL: str = Field(default="INFO")

    @field_validator("JWT_SECRET", "OTP_HMAC_KEY")
    @classmethod
    def _secret_long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().encode()) < MIN_SECRET_BYTES:
            raise ValueError(f"must be at least {MIN_SECRET_BYTES} bytes long")
        return value

    @property
    def is_production(self) -> bool:
        return self.ENV == "production"

    @property
    def is_development(self) -> bool:
        return self.ENV == "development"


@lru_cache
def get_settings() -> Settings:
    # Values come from the environment; pydantic raises if a required secret is missing.
    return Settings()

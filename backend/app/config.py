"""Application settings, loaded from environment variables and backend/.env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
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

    # Comma-separated list of browser origins allowed by CORS (local dev, Vercel, ...).
    FRONTEND_ORIGIN: str = "http://localhost:8443"

    SMTP_HOST: str = "localhost"
    SMTP_PORT: int = 1025
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: SecretStr | None = None
    SMTP_STARTTLS: bool = False
    # Demo escape hatch for hosts that block SMTP (e.g. Render free): also write one-time
    # codes to the server log. Leave off for real users.
    DEMO_LOG_OTP_CODES: bool = False
    # Serve Swagger UI at /api/docs even in production (off by default).
    ENABLE_API_DOCS: bool = False
    MAIL_FROM: str = "Tradexa <no-reply@tradexa.local>"

    GOOGLE_CLIENT_ID: str = ""

    UPLOAD_DIR: Path = BACKEND_DIR / "uploads"
    MAX_PHOTO_BYTES: int = 1024 * 1024
    MAX_BODY_BYTES: int = 2 * 1024 * 1024
    # Registration documents; matches MAX_DOCUMENT_BYTES in source/src/validation.ts.
    MAX_DOCUMENT_BYTES: int = 10 * 1024 * 1024
    # Shipment / clearance documents; the Document Center has always allowed 20 MB.
    MAX_TRADE_DOCUMENT_BYTES: int = 20 * 1024 * 1024

    # Where uploaded files live. "local" writes under UPLOAD_DIR (dev/tests); "s3" uses any
    # S3-compatible private bucket (AWS S3, Cloudflare R2, Supabase Storage).
    STORAGE_BACKEND: Literal["local", "s3"] = "local"
    ALLOW_LOCAL_STORAGE_IN_PRODUCTION: bool = False
    S3_ENDPOINT_URL: str | None = None
    S3_BUCKET: str | None = None
    S3_ACCESS_KEY_ID: str | None = None
    S3_SECRET_ACCESS_KEY: SecretStr | None = None
    S3_REGION: str | None = None

    # Registration fee, always taken from here and never from the client.
    PAYMENT_PROVIDER: Literal["mock"] = "mock"
    REGISTRATION_FEE_MINOR: int = 100_000  # poisha: 1,000 BDT
    REGISTRATION_FEE_CURRENCY: str = "BDT"
    # Paid human review of a shipment document (default; editable in Application Admin).
    HUMAN_REVIEW_FEE_MINOR: int = 20_000  # poisha: 200 BDT
    # Administrator-managed human document checking: fixed per file, never taken from a client.
    HUMAN_CHECK_FEE_MINOR: int = 125_000  # poisha: 1,250 BDT
    HUMAN_CHECK_CURRENCY: str = "BDT"
    HUMAN_CHECK_MAX_FILES: int = 20

    # Official carrier / Customs updates pushed by an authorized integrator to
    # POST /api/integrations/official-updates, signed with HMAC-SHA256. Unset = endpoint off.
    OFFICIAL_UPDATES_SECRET: SecretStr | None = None
    OFFICIAL_UPDATES_SOURCE_NAME: str = "Official carrier / Customs feed"
    OFFICIAL_UPDATES_MAX_SKEW_SECONDS: int = 300

    # External AI services, called only by the server. Keys never reach the browser.
    DOCUMENT_VERIFICATION_URL: str | None = None
    DOCUMENT_VERIFICATION_API_KEY: SecretStr | None = None
    DOCUMENT_VERIFICATION_HEALTH_URL: str | None = None
    HUMAN_REVIEW_URL: str | None = None
    HUMAN_REVIEW_API_KEY: SecretStr | None = None
    HUMAN_REVIEW_HEALTH_URL: str | None = None
    BILL_OF_ENTRY_URL: str | None = None
    BILL_OF_ENTRY_API_KEY: SecretStr | None = None
    BILL_OF_ENTRY_HEALTH_URL: str | None = None
    AI_API_KEY_HEADER: str = "X-API-Key"
    AI_REQUEST_TIMEOUT_SECONDS: float = 60
    AI_HEALTH_TIMEOUT_SECONDS: float = 3
    # Jobs left RUNNING longer than this are marked TIMED_OUT at startup.
    AI_STALE_JOB_MINUTES: int = 10
    # Tests run AI jobs inline (awaited) instead of as background tasks.
    AI_JOBS_INLINE: bool = False

    # Built-in document verification (PDF text + Tesseract OCR, field extraction and
    # cross-document checks), used whenever DOCUMENT_VERIFICATION_URL is not set.
    LOCAL_VERIFICATION_ENABLED: bool = True
    # Path to the tesseract binary when it isn't on PATH. Without it, scanned PDFs and
    # images can't be read and stay Pending Review.
    TESSERACT_CMD: str | None = None
    OCR_LANGUAGES: str = "eng"
    # Pages read per document, and the time a whole verification run may take.
    VERIFICATION_MAX_PAGES: int = 10
    LOCAL_VERIFICATION_TIMEOUT_SECONDS: float = 300

    # Google Gemini reads the fields of each document for the built-in verification (it
    # handles scans and unusual layouts far better than the rule-based reader). The
    # comparisons and rules stay in Tradexa's own code. Empty key = Gemini is off and the
    # rule-based reader is used. Get a key at https://aistudio.google.com/apikey.
    GEMINI_API_KEY: SecretStr | None = None
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    # Used automatically while the main model's free quota is used up. Empty = no backup.
    GEMINI_FALLBACK_MODEL: str | None = "gemini-3.1-flash-lite"
    GEMINI_TIMEOUT_SECONDS: float = 90
    # Extra tries after a "too many requests" or "overloaded" answer (free-tier limits).
    GEMINI_MAX_RETRIES: int = 3

    # Periodic checks (trade flags, licence expiry, AI failure alerts); one instance runs
    # them at a time, guarded by a Postgres advisory lock.
    PERIODIC_CHECKS_ENABLED: bool = True
    PERIODIC_CHECK_SECONDS: int = 900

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

    @field_validator("DATABASE_URL", "TEST_DATABASE_URL")
    @classmethod
    def _async_driver(cls, value: str) -> str:
        """Hosting providers (Render, Heroku) hand out postgres:// URLs; use asyncpg."""
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                value = "postgresql+asyncpg://" + value[len(prefix) :]
        # asyncpg calls libpq's sslmode "ssl".
        return value.replace("?sslmode=", "?ssl=").replace("&sslmode=", "&ssl=")

    @model_validator(mode="after")
    def _storage_configured(self) -> "Settings":
        if self.STORAGE_BACKEND == "s3":
            missing = [
                name
                for name in ("S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY")
                if not getattr(self, name)
            ]
            if missing:
                raise ValueError(f"STORAGE_BACKEND=s3 needs {', '.join(missing)}")
        elif self.is_production and not self.ALLOW_LOCAL_STORAGE_IN_PRODUCTION:
            raise ValueError(
                "STORAGE_BACKEND=local loses files on every redeploy. Configure S3_* and set "
                "STORAGE_BACKEND=s3, or set ALLOW_LOCAL_STORAGE_IN_PRODUCTION=true."
            )
        return self

    @field_validator(
        "DOCUMENT_VERIFICATION_URL",
        "HUMAN_REVIEW_URL",
        "BILL_OF_ENTRY_URL",
        "DOCUMENT_VERIFICATION_HEALTH_URL",
        "HUMAN_REVIEW_HEALTH_URL",
        "BILL_OF_ENTRY_HEALTH_URL",
    )
    @classmethod
    def _service_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip().rstrip("/")
        if not value.startswith(("https://", "http://")):
            raise ValueError("must be an http(s) URL")
        return value

    @field_validator("OFFICIAL_UPDATES_SECRET")
    @classmethod
    def _official_secret(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None or not value.get_secret_value().strip():
            return None
        if len(value.get_secret_value().encode()) < 32:
            raise ValueError("must be at least 32 bytes")
        return value

    @property
    def frontend_origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.FRONTEND_ORIGIN.split(",") if o.strip()]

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

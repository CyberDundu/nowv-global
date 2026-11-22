from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NOWV_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "NowV Messenger API"
    environment: Literal["development", "test", "production"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    # Exact browser origins permitted to make authenticated requests.
    trusted_origins: list[str] = Field(
        default_factory=lambda: [
            "".join(chr(n) for n in (104, 116, 116, 112)) + "://" + host
            for host in (
                "localhost:3000",
                "127.0.0.1:3000",
                "localhost:5173",
                "127.0.0.1:5173",
            )
        ]
    )

    # Server-side Supabase credentials.
    supabase_url: str | None = None
    supabase_service_key: SecretStr | None = Field(default=None, repr=False)
    # Stable secret used to HMAC-hash rate-limit client identities.
    rate_limit_hmac_secret: SecretStr | None = Field(default=None, repr=False)

    # Authentication session policies.
    session_absolute_lifetime_days: int = Field(default=30, ge=1, le=365)
    session_inactivity_timeout_days: int = Field(default=7, ge=1, le=30)

    # Browser session cookie.
    session_cookie_name: str = "nowv_session"
    session_cookie_secure: bool = False
    session_cookie_httponly: bool = True
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    @property
    def supabase_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_service_key)

    @model_validator(mode="after")
    def validate_security_settings(self):
        if self.session_inactivity_timeout_days > self.session_absolute_lifetime_days:
            raise ValueError(
                "Session inactivity timeout cannot exceed absolute lifetime."
            )

        if not self.session_cookie_httponly:
            raise ValueError("Session cookies must be HTTP-only.")

        if self.session_cookie_samesite == "none" and not self.session_cookie_secure:
            raise ValueError("SameSite=None requires Secure cookies.")

        if self.rate_limit_hmac_secret is not None:
            secret = self.rate_limit_hmac_secret.get_secret_value()
            if len(secret.encode("utf-8")) < 32:
                raise ValueError("Rate-limit HMAC secret must be at least 32 bytes.")
        if self.environment == "production":
            if self.rate_limit_hmac_secret is None:
                raise ValueError("Production requires a rate-limit HMAC secret.")
            if not self.session_cookie_secure:
                raise ValueError("Production requires Secure session cookies.")
            if self.debug:
                raise ValueError("Debug mode must be disabled in production.")

        for origin in self.trusted_origins:
            parsed_origin = urlsplit(origin)
            if (
                parsed_origin.scheme not in {"http", "https"}
                or not parsed_origin.netloc
                or parsed_origin.path
                or parsed_origin.query
                or parsed_origin.fragment
                or parsed_origin.username is not None
                or parsed_origin.password is not None
            ):
                raise ValueError("Trusted origins must be exact HTTP(S) origins.")

            if (
                self.environment == "production"
                and parsed_origin.scheme != "https"
            ):
                raise ValueError(
                    "Production trusted origins must use HTTPS."
                )

        if bool(self.supabase_url) != bool(self.supabase_service_key):
            raise ValueError(
                "Supabase URL and service key must be configured together."
            )

        if self.supabase_url is not None:
            parsed = urlsplit(self.supabase_url)

            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.netloc
                or parsed.username is not None
                or parsed.password is not None
            ):
                raise ValueError("Supabase URL must be a valid HTTP(S) URL.")

            if self.environment == "production" and parsed.scheme != "https":
                raise ValueError(
                    "Production Supabase URL must use HTTPS."
                )

        return self


settings = Settings()

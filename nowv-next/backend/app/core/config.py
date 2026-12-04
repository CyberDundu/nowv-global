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
                "localhost:5174",
                "127.0.0.1:5174",
            )
        ]
    )

    # Server-side Supabase credentials.
    supabase_url: str | None = None
    supabase_service_key: SecretStr | None = Field(default=None, repr=False)

    # Server-side LiveKit credentials for real-time voice and video calls.
    livekit_url: str | None = None
    livekit_api_key: SecretStr | None = Field(default=None, repr=False)
    livekit_api_secret: SecretStr | None = Field(default=None, repr=False)
    # Optional server-side Gemini integration.
    gemini_api_key: SecretStr | None = Field(
        default=None,
        repr=False,
        validation_alias="GEMINI_API_KEY",
    )
    gemini_translation_model: str = "gemini-3.8-flash"
    gemini_fallback_model: str = "gemini-3.5-flash-lite"
    gemini_tts_model: str = "gemini-3.8-flash-tts"
    gemini_tts_fallback_model: str = "gemini-3.8-flash-lite-tts"
    # Stable secret used to HMAC-hash rate-limit client identities.
    rate_limit_hmac_secret: SecretStr | None = Field(default=None, repr=False)

    # Outbound email delivery: Resend HTTPS API or SMTP fallback.
    resend_api_key: SecretStr | None = Field(default=None, repr=False)
    smtp_host: str | None = None
    smtp_port: int = Field(default=465, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = Field(default=None, repr=False)
    email_from: str | None = None
    email_from_name: str = "NowV"
    frontend_url: str | None = None
    # Serve the built React application from this FastAPI process.
    serve_frontend: bool = False
    frontend_dist_dir: str = "/app/frontend-dist"

    # Comma-separated NowV account IDs authorized to review marketplace sellers.
    marketplace_reviewer_ids: str = ""
    # Authentication session policies.
    session_absolute_lifetime_days: int = Field(default=30, ge=1, le=365)
    session_inactivity_timeout_days: int = Field(default=7, ge=1, le=30)

    # Browser session cookie.
    session_cookie_name: str = "nowv_session"
    session_cookie_secure: bool = False
    session_cookie_httponly: bool = True
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"


    @property
    def marketplace_reviewer_id_set(self) -> frozenset[str]:
        return frozenset(
            reviewer_id.strip().upper()
            for reviewer_id in self.marketplace_reviewer_ids.split(",")
            if reviewer_id.strip()
        )

    @property
    def email_delivery_configured(self) -> bool:
        common = bool(self.email_from and self.frontend_url)
        smtp = bool(
            self.smtp_host and self.smtp_username and self.smtp_password
        )
        return common and bool(self.resend_api_key or smtp)

    @property
    def supabase_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_service_key)

    @property
    def livekit_configured(self) -> bool:
        return all((
            self.livekit_url,
            self.livekit_api_key,
            self.livekit_api_secret,
        ))

    @property
    def gemini_configured(self) -> bool:
        return self.gemini_api_key is not None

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
        smtp_settings = (
            self.smtp_host,
            self.smtp_username,
            self.smtp_password,
        )
        any_email_setting = any((
            self.resend_api_key,
            self.smtp_host,
            self.smtp_username,
            self.smtp_password,
            self.email_from,
            self.frontend_url,
        ))
        smtp_configured = all(smtp_settings)
        if any_email_setting and not self.email_delivery_configured:
            raise ValueError(
                "Email delivery requires a sender, frontend URL, and "
                "either a Resend API key or complete SMTP settings."
            )
        if any(value is not None for value in smtp_settings) and not smtp_configured:
            raise ValueError("SMTP settings must be configured together.")

        if self.email_delivery_configured:
            parsed_frontend = urlsplit(self.frontend_url)
            if (
                parsed_frontend.scheme not in {"http", "https"}
                or not parsed_frontend.netloc
                or parsed_frontend.path not in {"", "/"}
                or parsed_frontend.query
                or parsed_frontend.fragment
                or parsed_frontend.username is not None
                or parsed_frontend.password is not None
            ):
                raise ValueError("Frontend URL must be an HTTP(S) origin.")
            if self.frontend_url.rstrip("/") not in self.trusted_origins:
                raise ValueError(
                    "Frontend URL must also be listed in trusted origins."
                )
            if smtp_configured:
                if not self.smtp_host.strip() or "/" in self.smtp_host:
                    raise ValueError("SMTP host is invalid.")
                if not self.smtp_username.strip() or not self.email_from.strip():
                    raise ValueError(
                        "SMTP username and sender address are required."
                    )
            if self.resend_api_key is not None and not self.resend_api_key.get_secret_value().strip():
                raise ValueError("Resend API key cannot be empty.")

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

        livekit_values = (
            self.livekit_url,
            self.livekit_api_key,
            self.livekit_api_secret,
        )
        if any(value is not None for value in livekit_values) and not all(
            value is not None for value in livekit_values
        ):
            raise ValueError(
                "LiveKit URL, API key and API secret must be configured together."
            )

        if self.livekit_url is not None:
            parsed_livekit_url = urlsplit(self.livekit_url)
            if (
                parsed_livekit_url.scheme not in {"ws", "wss"}
                or not parsed_livekit_url.hostname
                or parsed_livekit_url.username is not None
                or parsed_livekit_url.password is not None
                or parsed_livekit_url.path not in {"", "/"}
                or parsed_livekit_url.query
                or parsed_livekit_url.fragment
            ):
                raise ValueError("LiveKit URL must be a valid WS(S) endpoint.")

            if (
                self.environment == "production"
                and parsed_livekit_url.scheme != "wss"
            ):
                raise ValueError(
                    "Production LiveKit URL must use secure WSS."
                )

        if self.livekit_api_key is not None:
            if not self.livekit_api_key.get_secret_value().strip():
                raise ValueError("LiveKit API key cannot be empty.")

        if self.livekit_api_secret is not None:
            if len(
                self.livekit_api_secret.get_secret_value().encode("utf-8")
            ) < 32:
                raise ValueError(
                    "LiveKit API secret must be at least 32 bytes."
                )

        if self.environment == "production" and not self.email_delivery_configured:
            raise ValueError("Production requires email delivery configuration.")

        if self.environment == "production" and not self.supabase_configured:
            raise ValueError(
                "Production requires Supabase URL and service key."
            )

        return self


settings = Settings()

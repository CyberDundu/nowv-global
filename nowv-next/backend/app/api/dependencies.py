from functools import lru_cache
from datetime import timedelta

from fastapi import HTTPException, Request

from app.core.config import settings
from app.core.supabase import create_supabase_client
from app.repositories.supabase_auth import SupabaseAuthRepository
from app.repositories.supabase_sessions import SupabaseSessionRepository
from app.services.auth import AuthService
from app.services.sessions import SessionService


@lru_cache(maxsize=1)
def get_supabase_client():
    client = create_supabase_client(settings)
    if client is None:
        raise RuntimeError("Supabase is not configured.")
    return client


def get_auth_service() -> AuthService:
    try:
        return AuthService(
            SupabaseAuthRepository(get_supabase_client())
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Authentication service is not configured.",
        ) from exc


def get_session_service() -> SessionService:
    try:
        repository = SupabaseSessionRepository(get_supabase_client())
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Session service is not configured.",
        ) from exc

    return SessionService(
        repository,
        inactivity_timeout=timedelta(
            days=settings.session_inactivity_timeout_days
        ),
        absolute_lifetime=timedelta(
            days=settings.session_absolute_lifetime_days
        ),
    )


def require_trusted_origin(request: Request) -> None:
    origin = request.headers.get("origin")

    if not origin or origin not in settings.trusted_origins:
        raise HTTPException(
            status_code=403,
            detail="Request origin is not trusted.",
        )


def get_current_session(request: Request):
    from app.services.sessions import SessionRecord

    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required.")

    service = get_session_service()
    session = service.authenticate_session(token)

    if not isinstance(session, SessionRecord):
        raise HTTPException(status_code=401, detail="Session expired or invalid.")

    return session

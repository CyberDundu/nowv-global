from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.api.dependencies import (
    get_auth_service,
    get_current_session,
    get_session_service,
    require_login_rate_limit,
    require_register_rate_limit,
    require_trusted_origin,
)
from app.api.schemas import (
    ClaimUsernameRequest,
    LoginRequest,
    RegisterRequest,
)
from app.core.config import settings
from app.repositories.supabase_auth import UsernameTakenError
from app.services.auth import (
    AuthService,
    InvalidCredentialsError,
    InvalidRegistrationError,
    LoginLockedError,
    LoginAdmissionLimitedError,
    LoginAdmissionUnavailableError,
    UsernameUnavailableError,
)
from app.services.sessions import SessionService


router = APIRouter(prefix="/auth", tags=["Authentication"])


def set_session_cookie(response: Response, token: str, expires_at) -> None:
    from datetime import datetime, timezone

    remaining = int(
        (expires_at - datetime.now(timezone.utc)).total_seconds()
    )

    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=max(0, remaining),
        expires=expires_at,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
    )


@router.post("/register", status_code=201)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    _: None = Depends(require_trusted_origin),
    __: None = Depends(require_register_rate_limit),
    auth: AuthService = Depends(get_auth_service),
    sessions: SessionService = Depends(get_session_service),
):
    try:
        result = auth.register(
            username=payload.username,
            display_name=payload.display_name,
            preferred_lang=payload.preferred_lang,
            password=payload.password,
        )
    except InvalidRegistrationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except UsernameUnavailableError:
        raise HTTPException(
            status_code=409,
            detail="That username is unavailable.",
        ) from None
    except UsernameTakenError:
        raise HTTPException(
            status_code=409,
            detail="That username is unavailable.",
        ) from None

    created = sessions.create_session(
        result.user_id,
        user_agent=request.headers.get("user-agent"),
    )
    set_session_cookie(response, created.token, created.expires_at)

    return {
        "user": result.profile,
        "session_expires_at": created.expires_at,
    }


@router.post("/login")
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    _: None = Depends(require_trusted_origin),
    __: None = Depends(require_login_rate_limit),
    auth: AuthService = Depends(get_auth_service),
    sessions: SessionService = Depends(get_session_service),
):
    try:
        result = auth.login(
            identifier=payload.identifier,
            password=payload.password,
        )
    except LoginLockedError:
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Try again in 15 minutes.",
        ) from None
    except LoginAdmissionLimitedError as exc:
        raise HTTPException(
            status_code=429,
            detail="Login capacity is temporarily limited. Try again shortly.",
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from None
    except LoginAdmissionUnavailableError:
        raise HTTPException(
            status_code=503,
            detail="Login is temporarily unavailable. Please try again.",
            headers={"Retry-After": "1"},
        ) from None
    except InvalidCredentialsError:
        raise HTTPException(
            status_code=401,
            detail="Invalid username/NowV ID or password.",
        ) from None

    created = sessions.create_session(
        result.user_id,
        user_agent=request.headers.get("user-agent"),
    )
    set_session_cookie(response, created.token, created.expires_at)

    return {
        "user": result.profile,
        "session_expires_at": created.expires_at,
    }


@router.get("/me")
def current_user(
    session=Depends(get_current_session),
    auth: AuthService = Depends(get_auth_service),
):
    user = auth.repository.get_user_by_id(session.user_id)

    if user is None:
        raise HTTPException(status_code=401, detail="Account not found.")

    return {
        "user": auth.public_user(user),
        "session": {
            "session_id": session.session_id,
            "expires_at": session.expires_at,
            "absolute_expires_at": session.absolute_expires_at,
        },
    }


@router.post("/claim-username")
def claim_username(
    payload: ClaimUsernameRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    auth: AuthService = Depends(get_auth_service),
):
    try:
        user = auth.claim_username(
            user_id=session.user_id,
            username=payload.username,
        )
    except InvalidRegistrationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except UsernameUnavailableError:
        raise HTTPException(
            status_code=409,
            detail="That username is unavailable.",
        ) from None

    return {"user": user}


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    _: None = Depends(require_trusted_origin),
    sessions: SessionService = Depends(get_session_service),
):
    token = request.cookies.get(settings.session_cookie_name)

    if token:
        sessions.revoke_current_session(token)

    clear_session_cookie(response)
    return {"message": "Logged out."}


@router.post("/logout-all")
def logout_all(
    response: Response,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    sessions: SessionService = Depends(get_session_service),
):
    # The user ID comes from the authenticated session, never the request.
    revoked_count = sessions.revoke_all_sessions(session.user_id)
    clear_session_cookie(response)

    return {
        "message": "All sessions have been revoked.",
        "revoked_sessions": revoked_count,
    }

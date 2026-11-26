from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.api.dependencies import (
    get_auth_service,
    get_current_session,
    get_email_verification_service,
    get_rate_limit_service,
    get_session_service,
    require_login_rate_limit,
    require_register_rate_limit,
    require_resend_verification_rate_limit,
    require_trusted_origin,
    require_verify_email_rate_limit,
)
from app.api.schemas import (
    ClaimUsernameRequest,
    LoginRequest,
    RegisterRequest,
    ResendVerificationRequest,
    VerifyEmailRequest,
    UpdateProfileRequest,
)
from app.core.config import settings
from app.repositories.supabase_auth import (
    EmailTakenError,
    UsernameTakenError,
)
from app.services.auth import (
    AuthService,
    EmailNotVerifiedError,
    EmailUnavailableError,
    InvalidCredentialsError,
    InvalidRegistrationError,
    LoginLockedError,
    LoginAdmissionLimitedError,
    LoginAdmissionUnavailableError,
    UsernameUnavailableError,
)
from app.services.email_verification import (
    EmailVerificationService,
    InvalidEmailVerificationToken,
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
    _: None = Depends(require_trusted_origin),
    __: None = Depends(require_register_rate_limit),
    auth: AuthService = Depends(get_auth_service),
    verification: EmailVerificationService = Depends(
        get_email_verification_service
    ),
):
    try:
        result = auth.register(
            username=payload.username,
            email=str(payload.email),
            display_name=payload.display_name,
            preferred_lang=payload.preferred_lang,
            password=payload.password,
        )
    except InvalidRegistrationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (UsernameUnavailableError, UsernameTakenError):
        raise HTTPException(
            status_code=409,
            detail="That username is unavailable.",
        ) from None
    except (EmailUnavailableError, EmailTakenError):
        raise HTTPException(
            status_code=409,
            detail="That email address is unavailable.",
        ) from None

    try:
        user = auth.repository.get_user_by_id(result.user_id)
        if user is None:
            raise RuntimeError("Created account could not be retrieved.")

        verification.send_for_user(user)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Your account was created, but the verification email "
                "could not be sent. Please try resending it."
            ),
        ) from exc

    return {
        "message": (
            "Account created. Check your email for a verification link."
        ),
        "email": str(payload.email),
    }


@router.post("/verify-email")
def verify_email(
    payload: VerifyEmailRequest,
    _: None = Depends(require_trusted_origin),
    __: None = Depends(require_verify_email_rate_limit),
    verification: EmailVerificationService = Depends(
        get_email_verification_service
    ),
):
    try:
        verification.verify(payload.token)
    except InvalidEmailVerificationToken:
        raise HTTPException(
            status_code=400,
            detail="This verification link is invalid or has expired.",
        ) from None
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Email verification is temporarily unavailable.",
        ) from exc

    return {"message": "Email verified. You can now sign in."}


@router.post("/resend-verification")
def resend_verification(
    payload: ResendVerificationRequest,
    _: None = Depends(require_trusted_origin),
    __: None = Depends(require_resend_verification_rate_limit),
    verification: EmailVerificationService = Depends(
        get_email_verification_service
    ),
    rate_limits=Depends(get_rate_limit_service),
):
    try:
        decision = rate_limits.check_subject(
            scope="auth_resend_email",
            subject=str(payload.email),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Rate-limit service is unavailable.",
        ) from exc

    if not decision.allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Try again later.",
            headers={
                "Retry-After": str(max(1, decision.retry_after_seconds))
            },
        )

    try:
        verification.resend(str(payload.email))
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Unable to process the verification request right now.",
        ) from exc

    return {
        "message": (
            "If this address has an unverified account, "
            "a verification email will be sent."
        )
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
    except EmailNotVerifiedError:
        raise HTTPException(
            status_code=403,
            detail="Please verify your email address before signing in.",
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


@router.patch("/profile")
def update_profile(
    payload: UpdateProfileRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    auth: AuthService = Depends(get_auth_service),
):
    try:
        user = auth.update_profile(
            user_id=session.user_id,
            display_name=payload.display_name,
            preferred_lang=payload.preferred_lang,
        )
    except InvalidRegistrationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except InvalidCredentialsError:
        raise HTTPException(
            status_code=401,
            detail="Account not found.",
        ) from None

    return {"user": user}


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

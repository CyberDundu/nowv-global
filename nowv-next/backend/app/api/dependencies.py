from datetime import timedelta
from functools import lru_cache

from fastapi import Depends, HTTPException, Request
from storage3 import SyncStorageClient

from app.core.config import settings
from app.core.supabase import create_supabase_client
from app.repositories.supabase_auth import SupabaseAuthRepository
from app.repositories.supabase_sessions import SupabaseSessionRepository
from app.services.auth import AuthService
from app.services.sessions import SessionService


def _create_supabase_storage_client():
    """Create a Storage client compatible with both Supabase key formats."""
    if not settings.supabase_configured:
        raise RuntimeError("Supabase Storage is not configured.")

    service_key = settings.supabase_service_key.get_secret_value()

    if service_key.startswith("sb_secret_"):
        # New secret keys are not JWTs: send them as apikey only.
        return SyncStorageClient(
            url=f"{settings.supabase_url.rstrip('/')}/storage/v1",
            headers={"apikey": service_key},
        )

    # Retain the legacy service_role JWT behavior for local environments.
    from supabase import create_client

    return create_client(settings.supabase_url, service_key)



@lru_cache(maxsize=1)
def _create_product_image_storage():
    from app.services.product_image_storage import (
        PrivateProductImageStorage,
        SupabaseProductImageStorage,
    )

    if settings.environment != "production":
        return PrivateProductImageStorage()

    if not settings.supabase_configured:
        raise RuntimeError("Supabase product-image storage is not configured.")


    storage_client = _create_supabase_storage_client()
    return SupabaseProductImageStorage(storage_client)



@lru_cache(maxsize=1)
def _create_attachment_storage():
    from app.services.attachment_storage import (
        PrivateAttachmentStorage,
        SupabaseAttachmentStorage,
    )

    if settings.environment != "production":
        return PrivateAttachmentStorage()

    if not settings.supabase_configured:
        raise RuntimeError(
            "Supabase attachment storage is not configured."
        )


    try:
        storage_client = _create_supabase_storage_client()
    except Exception as exc:
        raise RuntimeError(
            "Supabase attachment storage is unavailable."
        ) from exc

    return SupabaseAttachmentStorage(storage_client)


@lru_cache(maxsize=1)
def _create_voice_storage():
    from app.services.voice_storage import (
        PrivateVoiceStorage,
        SupabaseVoiceStorage,
    )

    # Local development and tests retain their existing filesystem storage.
    if settings.environment != "production":
        return PrivateVoiceStorage()

    if not settings.supabase_configured:
        raise RuntimeError("Supabase voice storage is not configured.")


    try:
        storage_client = _create_supabase_storage_client()
    except Exception as exc:
        raise RuntimeError(
            "Supabase voice storage is unavailable."
        ) from exc

    return SupabaseVoiceStorage(storage_client)

def get_product_image_storage():
    try:
        return _create_product_image_storage()
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Product-image storage is unavailable.",
        ) from exc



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


def get_email_verification_service():
    if not settings.email_delivery_configured:
        raise HTTPException(
            status_code=503,
            detail="Email verification is not configured.",
        )

    try:
        from app.services.email_delivery import EmailDeliveryService
        from app.services.email_verification import EmailVerificationService

        repository = SupabaseAuthRepository(get_supabase_client())
        delivery = EmailDeliveryService(settings)

        return EmailVerificationService(repository, delivery)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Email verification service is unavailable.",
        ) from exc



def get_messaging_service():
    try:
        from app.repositories.supabase_messaging import (
            SupabaseMessagingRepository,
        )
        from app.services.messaging import MessagingService
        from app.services.gemini_service import GeminiTranslationService
        from app.services.speech import GTTSpeechService

        repository = SupabaseMessagingRepository(get_supabase_client())
        translator = GeminiTranslationService(settings)
        speech = GTTSpeechService()
        return MessagingService(
            repository,
            voice_storage=_create_voice_storage(),
            attachment_storage=_create_attachment_storage(),
            translation_service=translator,
            speech_service=speech,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Messaging service is not configured.",
        ) from exc



def get_calling_service():
    from app.repositories.supabase_calling import SupabaseCallingRepository
    from app.services.calling import (
        CallingService,
        LiveKitRoomManager,
        LiveKitTokenService,
    )

    try:
        repository = SupabaseCallingRepository(get_supabase_client())
        return CallingService(
            repository,
            LiveKitTokenService(settings),
            LiveKitRoomManager(settings),
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Calling service is temporarily unavailable.",
        ) from exc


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
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )

    service = get_session_service()
    session = service.authenticate_session(token)

    if not isinstance(session, SessionRecord):
        raise HTTPException(
            status_code=401,
            detail="Session expired or invalid.",
        )

    return session



def require_marketplace_reviewer(
    session=Depends(get_current_session),
) -> None:
    if session.user_id.upper() not in settings.marketplace_reviewer_id_set:
        raise HTTPException(
            status_code=403,
            detail="Marketplace reviewer access required.",
        )

def get_rate_limit_service():
    from app.services.rate_limits import RateLimitService

    secret = settings.rate_limit_hmac_secret

    if secret is None:
        raise HTTPException(
            status_code=503,
            detail="Rate-limit service is not configured.",
        )

    try:
        repository = SupabaseAuthRepository(get_supabase_client())

        return RateLimitService(
            repository,
            secret=secret.get_secret_value(),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Rate-limit service is unavailable.",
        ) from exc


def _enforce_rate_limit(
    request: Request,
    service,
    scope: str,
) -> None:
    if request.client is None or not request.client.host:
        raise HTTPException(
            status_code=503,
            detail="Client identity is unavailable.",
        )

    try:
        decision = service.check(
            scope=scope,
            client_host=request.client.host,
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


def require_login_rate_limit(
    request: Request,
    service=Depends(get_rate_limit_service),
) -> None:
    _enforce_rate_limit(request, service, "auth_login")


def require_register_rate_limit(
    request: Request,
    service=Depends(get_rate_limit_service),
) -> None:
    _enforce_rate_limit(request, service, "auth_register")


def require_resend_verification_rate_limit(
    request: Request,
    service=Depends(get_rate_limit_service),
) -> None:
    _enforce_rate_limit(request, service, "auth_resend_verification")


def require_verify_email_rate_limit(
    request: Request,
    service=Depends(get_rate_limit_service),
) -> None:
    _enforce_rate_limit(request, service, "auth_verify_email")



def get_marketplace_service():
    try:
        from app.repositories.supabase_marketplace import (
            SupabaseMarketplaceRepository,
        )
        from app.services.marketplace import MarketplaceService

        repository = SupabaseMarketplaceRepository(get_supabase_client())
        return MarketplaceService(repository)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Marketplace service is not configured.",
        ) from exc

def get_marketplace_product_service():
    try:
        from app.repositories.supabase_marketplace_products import (
            SupabaseMarketplaceProductRepository,
        )
        from app.services.marketplace_products import MarketplaceProductService

        repository = SupabaseMarketplaceProductRepository(get_supabase_client())
        return MarketplaceProductService(
            repository,
            get_product_image_storage(),
        )
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Marketplace product service is not configured.",
        ) from exc

def get_marketplace_cart_service():
    try:
        from app.repositories.supabase_marketplace_cart import (
            SupabaseMarketplaceCartRepository,
        )
        from app.services.marketplace_cart import MarketplaceCartService

        repository = SupabaseMarketplaceCartRepository(get_supabase_client())
        return MarketplaceCartService(
            repository,
            get_marketplace_product_service(),
        )
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Marketplace cart service is not configured.",
        ) from exc


def get_marketplace_order_confirmation_service():
    try:
        from app.repositories.supabase_marketplace_orders import (
            SupabaseMarketplaceOrdersRepository,
        )
        from app.services.marketplace_orders import (
            MarketplaceOrderConfirmationService,
        )

        repository = SupabaseMarketplaceOrdersRepository(
            get_supabase_client()
        )
        return MarketplaceOrderConfirmationService(repository)
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Marketplace order confirmation service is not configured.",
        ) from exc


def get_marketplace_offers_service():
    try:
        from app.repositories.supabase_marketplace_offers import (
            SupabaseMarketplaceOffersRepository,
        )
        from app.services.marketplace_offers import MarketplaceOffersService

        repository = SupabaseMarketplaceOffersRepository(get_supabase_client())
        return MarketplaceOffersService(repository)
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Marketplace offers service is not configured.",
        ) from exc


def get_marketplace_favorites_service():
    try:
        from app.repositories.supabase_marketplace_favorites import (
            SupabaseMarketplaceFavoritesRepository,
        )
        from app.services.marketplace_favorites import (
            MarketplaceFavoritesService,
        )

        repository = SupabaseMarketplaceFavoritesRepository(get_supabase_client())
        return MarketplaceFavoritesService(
            repository,
            get_marketplace_product_service(),
        )
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Marketplace favourites service is not configured.",
        ) from exc


_exchange_rate_service = None


def get_exchange_rate_service():
    global _exchange_rate_service

    if _exchange_rate_service is None:
        from app.services.exchange_rates import ExchangeRateService

        _exchange_rate_service = ExchangeRateService()

    return _exchange_rate_service

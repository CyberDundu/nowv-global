import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.calls import router as calls_router
from app.api.messaging import router as messaging_router
from app.api.marketplace import router as marketplace_router
from app.core.config import settings
from app.core.middleware import RequestSizeLimitMiddleware
from app.core.security import PasswordCapacityExceeded


logger = logging.getLogger(__name__)

app = FastAPI(
    title=settings.app_name,
    debug=settings.debug,
)


@app.exception_handler(Exception)
async def handle_unexpected_exception(request: Request, exc: Exception):
    logger.exception(
        "Unhandled API exception: %s %s",
        request.method,
        request.url.path,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error."},
    )


@app.exception_handler(PasswordCapacityExceeded)
async def handle_password_capacity_exceeded(
    request: Request,
    exc: PasswordCapacityExceeded,
):
    logger.warning(
        "Password-processing capacity exhausted: %s %s",
        request.method,
        request.url.path,
    )
    return JSONResponse(
        status_code=503,
        content={
            "detail": "Authentication is temporarily busy. Try again shortly."
        },
        headers={"Retry-After": "1"},
    )


app.add_middleware(
    RequestSizeLimitMiddleware,
    max_body_size=64 * 1024,
    route_limits=(
        (
            "POST",
            r"/api/v1/messaging/conversations/"
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/voice",
            11 * 1024 * 1024,
        ),
        (
            "POST",
            r"/api/v1/messaging/conversations/"
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/attachments",
            51 * 1024 * 1024,
        ),
        (
            "POST",
            r"/api/v1/marketplace/products/"
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/images",
            6 * 1024 * 1024,
        ),
    ),
)

@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = (
        "camera=(self), microphone=(self), geolocation=()"
    )
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.trusted_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)


@app.get("/health", tags=["Health"])
def health_check() -> dict[str, str]:
    return {
        "status": "healthy",
        "service": "nowv-messenger-api",
    }


app.include_router(auth_router, prefix=settings.api_v1_prefix)
app.include_router(messaging_router, prefix=settings.api_v1_prefix)
app.include_router(calls_router, prefix=settings.api_v1_prefix)

app.include_router(marketplace_router, prefix=settings.api_v1_prefix)

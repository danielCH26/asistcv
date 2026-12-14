"""
FastAPI application main entry point.

Usa `create_app()` para que los tests puedan instanciar la app en modo
abierto o protegido sin contaminar el estado global. Los endpoints bajo
`/v1` exigen API key (pass-through cuando `BACKEND_API_KEY` no está
definida). `/health` y `/` quedan exentos; `/docs`, `/redoc` y
`/openapi.json` se deshabilitan en modo protegido para no exponer el
contrato.
"""

import asyncio
import uuid
from contextlib import asynccontextmanager
from time import perf_counter
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.deps import require_role, verify_api_key
from app.api.v1 import (
    adaptations,
    analyses,
    audit,
    auth,
    cv_chat,
    cvs,
    health,
    job_offers,
    match,
    ping,
    profiles,
    recruiter_candidates,
    recruiter_consent,
    users,
)
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.services.consent_gate import check_recruiter_consent


def create_app(settings: Settings | None = None) -> FastAPI:
    # Background tasks with a strong reference (asyncio GC gotcha).
    _background_tasks: set[asyncio.Task[None]] = set()
    """Construye la app. `settings=None` usa el singleton cacheado.

    En modo protegido (`backend_api_key` definida) se desactivan docs y
    openapi para no exponer el contrato; en dev/CI (sin key) siguen
    disponibles.
    """
    if settings is None:
        settings = get_settings()

    docs_enabled = not settings.backend_api_key

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> Any:
        configure_logging()
        logger = get_logger("app")
        logger.info(
            "application_startup",
            environment=settings.environment,
            auth_enabled=bool(settings.backend_api_key),
        )
        # El proveedor de cobro activo, a la vista. Sobre todo para detectar
        # `mock` en producción: el checkout "funciona", el usuario ve una
        # sesión de pago y nadie cobra nada. Es el fallo más caro y más
        # silencioso que puede tener el billing.
        logger.info(
            "billing_provider_activo",
            provider=settings.billing_provider_active,
            environment=settings.environment,
        )
        if settings.billing_provider_active == "mock" and settings.environment != "development":
            logger.warning(
                "billing_provider_es_mock",
                detail=(
                    "BILLING_PROVIDER_ACTIVE=mock fuera de desarrollo: los "
                    "checkouts no cobran nada."
                ),
            )
        # Offer catch-up (#55): fire-and-forget, never blocks startup.
        # Render free stops the process on sleep; every wake boots a fresh
        # process whose lifespan dispatches stale users' jobs here. Strong
        # reference held: create_task without one can be GC'd mid-run.
        from app.services.offer_catchup import run_offer_catchup

        catchup_task = asyncio.create_task(run_offer_catchup(settings))
        _background_tasks.add(catchup_task)
        catchup_task.add_done_callback(_background_tasks.discard)
        yield
        logger.info("application_shutdown")

    app = FastAPI(
        title=settings.app_name,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )

    # CORS middleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Request ID middleware
    class RequestIDMiddleware(BaseHTTPMiddleware):
        """Middleware to assign a unique ID to each request."""

        async def dispatch(self, request: Request, call_next):
            request_id = str(uuid.uuid4())
            request.state.request_id = request_id

            logger = get_logger("request")
            logger = logger.bind(request_id=request_id)

            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            return response

    app.add_middleware(RequestIDMiddleware)

    # Logging middleware
    class LoggingMiddleware(BaseHTTPMiddleware):
        """Middleware to log each request."""

        async def dispatch(self, request: Request, call_next):
            logger = get_logger("request")
            request_id = getattr(request.state, "request_id", "unknown")

            start_time = perf_counter()
            response = await call_next(request)
            duration = perf_counter() - start_time

            logger.info(
                "request_completed",
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                duration_ms=round(duration * 1000, 2),
                request_id=request_id,
            )

            return response

    app.add_middleware(LoggingMiddleware)

    # Root: metadata mínima, exenta de auth.
    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str]:
        return {
            "name": settings.app_name,
            "version": "0.1.0",
            "docs": "/docs" if docs_enabled else "disabled",
        }

    # Routers — /health y / exentos.
    app.include_router(health.router)

    # Passwordless auth: email-code request/verify + refresh/logout.
    app.include_router(
        auth.router,
        prefix=settings.api_prefix,
    )

    # Users endpoints require auth in both modes
    app.include_router(
        users.router,
        prefix=settings.api_prefix,
        dependencies=[Depends(verify_api_key)],
    )

    # These endpoints use optional_auth - they work without auth in open mode
    # but require auth in protected mode (when BACKEND_API_KEY is set)
    from app.api.deps import optional_auth

    app.include_router(
        ping.router,
        prefix=settings.api_prefix,
        dependencies=[Depends(optional_auth)],
    )
    app.include_router(
        match.router,
        prefix=settings.api_prefix,
        dependencies=[Depends(optional_auth)],
    )
    app.include_router(
        job_offers.router,
        prefix=settings.api_prefix,
    )
    app.include_router(
        analyses.router,
        prefix=settings.api_prefix,
        dependencies=[Depends(optional_auth)],
    )
    app.include_router(
        profiles.router,
        prefix=settings.api_prefix,
        dependencies=[Depends(optional_auth)],
    )
    app.include_router(
        cvs.router,
        prefix=settings.api_prefix,
        dependencies=[Depends(optional_auth)],
    )
    # CV-completion chat: same auth contract as /cvs (JWT required at the
    # endpoint; optional_auth lets the docs render in open mode).
    app.include_router(
        cv_chat.router,
        prefix=settings.api_prefix,
        dependencies=[Depends(optional_auth)],
    )
    # Adaptation endpoints require auth at the endpoint level
    # (``get_current_user``); the kill-switch (``require_adaptation_enabled``)
    # is declared on the adaptations router itself, not here, so it stays a
    # single source of truth and still answers 503 ahead of any 401/403.
    app.include_router(
        adaptations.router,
        prefix=settings.api_prefix,
    )

    # Audit endpoints are public (no auth required for anonymous funnel).
    # Mounted ONCE: a second include_router would expose the whole funnel
    # (and its rate limit) at the app root too.
    app.include_router(
        audit.router,
        prefix=settings.api_prefix,
    )
    # Internal cleanup endpoint (protected by AUDIT_CLEANUP_TOKEN). Lives on
    # its own router, mounted at the root (no /v1 prefix) so the retention
    # cron keeps calling POST /internal/audit/cleanup.
    app.include_router(
        audit.internal_router,
        prefix="",
    )

    # Recruiter consent endpoint (requires recruiter role)
    # Note: verify_api_key NOT included here — role_checker via require_role uses
    # Depends(get_current_user) which IS compatible with test dependency overrides.
    app.include_router(
        recruiter_consent.router,
        prefix=settings.api_prefix,
        dependencies=[Depends(require_role("recruiter"))],
    )

    # Recruiter candidates endpoints (requires recruiter role + consent)
    # Note: verify_api_key NOT included here — check_recruiter_consent uses
    # Depends(get_current_user) which IS compatible with test dependency overrides.
    app.include_router(
        recruiter_candidates.router,
        prefix=settings.api_prefix,
        dependencies=[Depends(check_recruiter_consent)],
    )

    # Clerk webhook endpoint (no auth - uses Svix signature verification)
    from app.api.webhooks import clerk as clerk_webhook

    app.include_router(
        clerk_webhook.router,
        prefix="/api/v1",
        include_in_schema=False,
    )

    # Billing endpoints. /plans is public (conversion funnel — visitors must
    # see pricing before signing up); the other endpoints enforce auth at the
    # endpoint level via Depends(get_current_user).
    from app.api.v1 import billing

    app.include_router(
        billing.router,
        prefix=settings.api_prefix,
    )

    # Stripe webhook endpoint (no auth - uses signature verification)
    from app.api.v1.webhooks import stripe as stripe_webhook

    app.include_router(
        stripe_webhook.router,
        prefix="/api/v1",
        include_in_schema=False,
    )

    # Lemon Squeezy webhook endpoint (no auth - uses HMAC signature)
    from app.api.v1.webhooks import lemonsqueezy as ls_webhook

    app.include_router(
        ls_webhook.router,
        prefix="/api/v1",
        include_in_schema=False,
    )

    # Wompi webhook endpoint (no auth - uses the X-Event-Checksum signature).
    # Mismo prefijo que los otros proveedores de pago: la URL que se configura
    # en el panel de Wompi es https://<host>/api/v1/webhooks/wompi. Sin este
    # include_router el pago se cobra pero la suscripcion nunca se activa.
    from app.api.v1.webhooks import wompi as wompi_webhook

    app.include_router(
        wompi_webhook.router,
        prefix="/api/v1",
        include_in_schema=False,
    )

    # Mercado Pago webhook endpoint (no auth - uses the x-signature HMAC).
    # La URL que se configura en el panel de Mercado Pago es
    # https://<host>/api/v1/webhooks/mercadopago.
    from app.api.v1.webhooks import mercadopago as mp_webhook

    app.include_router(
        mp_webhook.router,
        prefix="/api/v1",
        include_in_schema=False,
    )

    # Internal cleanup endpoint for the adaptation sweeper cron. No
    # router-level auth; per-endpoint BACKEND_API_KEY check inside the
    # handler. Mounted at /internal (no /v1 prefix) to match the
    # audit-retention cron wiring.
    from app.api.v1.internal import adaptations as internal_adaptations

    app.include_router(
        internal_adaptations.router,
        prefix="/internal",
    )

    # Internal cleanup endpoint for the refresh-token retention sweeper.
    # Same shape as the adaptation sweeper: no router-level auth, a
    # per-endpoint BACKEND_API_KEY check inside the handler, mounted at
    # /internal (no /v1 prefix) so the cron keeps calling
    # POST /internal/auth/refresh-tokens/cleanup.
    from app.api.v1.internal import refresh_tokens as internal_refresh_tokens

    app.include_router(
        internal_refresh_tokens.router,
        prefix="/internal",
    )

    # Internal endpoint that dispatches the offer-search pipeline (issue
    # #55). Same shape as the other sweepers: per-endpoint BACKEND_API_KEY
    # check inside the handler, mounted at /internal so the cron keeps
    # calling POST /internal/offers/run.
    from app.api.v1.internal import offers as internal_offers

    app.include_router(
        internal_offers.router,
        prefix="/internal",
    )

    return app


app = create_app()

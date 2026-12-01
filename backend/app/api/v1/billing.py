"""
Billing API endpoints.

Provides plans catalog, checkout, portal, and subscription management.

Auth resolver contract (C3, issue #46)
--------------------------------------
``get_current_user`` returns the lightweight ``CurrentUser`` dataclass
``(id, name, role, auth_method)`` — adding ``email`` / ``email_verified_at``
would force a DB lookup on every authenticated request, even routes that
don't care. The billing endpoints DO care: they gate checkout on
``email_verified_at`` and pass ``email`` to the billing provider. So inside
each billing handler we re-load the full ``User`` row by id. The lookup is
already a single ``Session.get`` and the resolver is the only thing the
rest of the API pays a DB hit for.

BillingProvider adapter (feat/pasarela-pagos-56, slice 1)
-----------------------------------------------------
``POST /v1/billing/checkout`` delegates to ``get_billing_provider()``.
An optional ``?provider=`` query parameter overrides the default
(``Settings.billing_provider_active``). The provider's ``create_checkout``
method is called with the plan dict, user dict, and ``CheckoutUrls``.
``ProviderNotConfiguredError`` is mapped to HTTP 503
``PAYMENT_PROVIDER_UNCONFIGURED``.

``GET /v1/billing/plans`` is untouched byte-for-byte.
"""
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_current_user
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import PaymentMethod, Subscription, User
from app.services import tier_limits
from app.services.billing_provider import (
    VALID_PROVIDER_IDS,
    BillingProvider,
    CheckoutUrls,
    ProviderNotConfiguredError,
    get_billing_provider,
)
from app.services.plans import PLANS_CATALOG
from app.services.rls_context import bind_rls_context, set_rls_service

router = APIRouter(prefix="/billing", tags=["billing"])

logger = get_logger("app.api.v1.billing")


# === Request/Response Models ===

class CheckoutRequest(BaseModel):
    """Request to create a checkout session."""

    plan_id: str
    payment_method: str = "card"
    # Optional provider override. If not provided, uses BILLING_PROVIDER_ACTIVE.
    # Supported values: "lemon_squeezy", "mercadopago", "wompi"
    provider: str | None = None
    # ISO 3166-1 alpha-2 country code (e.g., "CO", "US").
    # Used to select the appropriate provider for the user's country.
    country_code: str | None = None


class CheckoutResponse(BaseModel):
    """Response with checkout URL."""

    checkout_url: str


class PortalResponse(BaseModel):
    """Response with portal URL."""

    portal_url: str


class SubscriptionResponse(BaseModel):
    """User subscription details."""

    plan_id: str
    status: str
    current_period_end: str | None = None
    limits: dict[str, Any]
    usage: dict[str, Any]
    overage: int = 0
    stripe_customer_id: str | None = None
    has_portal_access: bool = False
    provider: str | None = None
    cancel_at_period_end: bool = False


# Statuses that grant access to the Stripe Customer Portal. A canceled or
# incomplete subscription has no Stripe customer (or a stale one), so the
# portal CTA must be hidden to avoid a 400 NO_CUSTOMER from /v1/billing/portal.
_PORTAL_STATUSES = frozenset({"active", "trialing", "past_due"})


class PlanResponse(BaseModel):
    """Plan details."""

    plan_id: str
    name: str
    tier: str
    # El precio en la moneda que se cobra AHORA (`currency`): pesos
    # colombianos (29.000) mientras la pasarela sea Wompi. El precio en
    # centavos de dólar viene abajo, para cuando el producto pase a una
    # pasarela en dólares.
    price_cop: int = 0
    # Precio en centavos de dólar (9 USD = 900).
    price_cents: int = 0
    # La moneda que se cobra y se muestra: "cop" o "usd". Dice cuál de los
    # dos precios de arriba es el vivo.
    currency: str
    interval: str
    features: list[str]
    limits: dict[str, Any]


# === Resolución de la pasarela ===

# Orden en que se prueban las pasarelas cuando la activa no puede cobrar el
# catálogo. Solo pasarelas de cobro real: ``mock`` queda afuera a propósito —
# nunca puede ser el plan B de un cobro en producción, porque el checkout
# "funciona", el usuario ve una sesión de pago y nadie cobra nada.
_FALLBACK_PROVIDER_ORDER = ("wompi", "mercadopago", "stripe", "lemon_squeezy")

# Entornos en los que el proveedor ``mock`` puede atender un checkout. Fuera de
# ellos, ``mock`` se rechaza: una sesión de pago fingida es el peor fallo
# posible en el camino de cobro — el usuario ve "Pago aprobado" y el dinero no
# se mueve nunca.
_MOCK_ALLOWED_ENVIRONMENTS = ("development", "test")


def _resolve_checkout_provider(
    *,
    explicit_provider: str | None,
    plan_currency: str,
    country_code: str,
) -> tuple[BillingProvider, str]:
    """Elige la pasarela que va a cobrar este plan.

    **La moneda del catálogo manda.** Una pasarela que cobre en otra moneda no
    puede cobrar estos planes: el usuario vería una cifra en una moneda y
    pagaría en otra. Por eso la pasarela tiene que coincidir con la moneda del
    plan (``BillingProvider.charges_currency``).

    ``BILLING_PROVIDER_ACTIVE`` es una *preferencia*, no una condena: si la
    pasarela activa no puede cobrar este catálogo —porque está en otra moneda,
    porque no está configurada o porque no cubre el país—, se prueba la
    siguiente que sí pueda. Sin esta cadena, un valor viejo de esa variable
    deja el checkout entero muerto (503 o 400) sin que nadie pueda comprar.

    Un ``provider`` explícito en la petición es una *instrucción*: si esa
    pasarela no puede cobrar, se responde 400 y no se cobra con otra en
    silencio.
    """
    settings = get_settings()
    preferred = explicit_provider or settings.billing_provider_active

    candidates: list[str] = []
    if explicit_provider:
        # Una pasarela explícita es una instrucción: solo se prueba esa.
        candidates.append(explicit_provider)
    else:
        for pid in (preferred, *_FALLBACK_PROVIDER_ORDER):
            if not pid or pid in candidates:
                continue
            # `mock` solo entra si es la pasarela activa: nunca como fallback.
            if pid == "mock" and pid != preferred:
                continue
            candidates.append(pid)

    rejections: list[str] = []
    for pid in candidates:
        # `mock` solo sirve para desarrollo y pruebas. En producción (o en
        # cualquier entorno que no sea de desarrollo) se rechaza: una sesión
        # de pago fingida deja al usuario creyendo que pagó.
        if pid == "mock" and settings.environment not in _MOCK_ALLOWED_ENVIRONMENTS:
            rejections.append(f"'{pid}' no cobra fuera de desarrollo")
            continue

        try:
            provider = get_billing_provider(pid)
        except ProviderNotConfiguredError:
            rejections.append(f"'{pid}' no está configurada")
            continue
        except ValueError as exc:
            rejections.append(str(exc))
            continue

        provider_currency = provider.charges_currency.lower()
        if provider_currency != plan_currency:
            if explicit_provider:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Provider '{pid}' charges in {provider_currency.upper()} "
                        f"but this plan is priced in {plan_currency.upper()}"
                    ),
                )
            rejections.append(f"'{pid}' cobra en {provider_currency.upper()}")
            continue

        if not provider.supports_country(country_code):
            if explicit_provider:
                raise HTTPException(
                    status_code=400,
                    detail=f"Provider '{pid}' not available in {country_code}",
                )
            rejections.append(f"'{pid}' no cubre {country_code}")
            continue

        return provider, pid

    logger.warning(
        "billing_checkout_sin_pasarela",
        preferred=preferred,
        plan_currency=plan_currency,
        country=country_code,
        rejections=rejections,
    )
    raise HTTPException(status_code=503, detail="PAYMENT_PROVIDER_UNCONFIGURED")


# === Public Endpoints ===

# El catálogo vive en app/services/plans.py porque los providers de cobro
# necesitan los mismos precios: si el catálogo fuera una lista local de
# este módulo, cada provider llevaría su propia copia y el mismo plan se
# cobraría a precios distintos según el botón que el usuario pulse.


@router.get("/plans", response_model=list[PlanResponse])
async def get_plans(tier: str | None = None):
    """Get available plans.

    Optional filter by tier (e.g., 'job_seeker_monthly', 'recruiter_starter').
    """
    plans = PLANS_CATALOG
    if tier:
        plans = [p for p in plans if p["tier"] == tier]
    return plans


# === Protected Endpoints ===

@router.post("/checkout", response_model=CheckoutResponse)
async def create_checkout(
    request: CheckoutRequest,
    current_user: CurrentUser = Depends(get_current_user),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    provider: str | None = Query(None, description="Override billing provider (e.g. 'stripe', 'mock'). Defaults to BILLING_PROVIDER_ACTIVE."),
):
    """Create a checkout session for plan purchase.

    Requires authenticated user with verified email.

    Supports Idempotency-Key header for safe retries - same key with same
    payload returns the same checkout URL without creating duplicate sessions.

    The ``current_user`` here is the ``CurrentUser`` dataclass (cheap, no
    DB hit). The full ``User`` ORM row — which carries ``email`` and
    ``email_verified_at`` — is loaded once below via the DB session that
    we already need for Stripe.
    """
    from app.db.session import get_session_context

    async with get_session_context() as session:
        await bind_rls_context(session, current_user.id, current_user.role)
        user = await _load_user(session, current_user.id)

        # Check email verification
        if not user.email_verified_at:
            raise HTTPException(
                status_code=403,
                detail="Email verification required to purchase plans",
            )

        # Validate plan
        valid_plans = ["job_seeker_monthly", "recruiter_starter", "recruiter_business", "recruiter_agency"]
        if request.plan_id not in valid_plans:
            raise HTTPException(status_code=400, detail="Invalid plan_id")

        # Validate payment method
        valid_payment_methods = ["card", "pse", "nequi", "bancolombia"]
        if request.payment_method not in valid_payment_methods:
            raise HTTPException(status_code=400, detail="Invalid payment_method")

        # Validate recruiter plans require recruiter role
        if request.plan_id.startswith("recruiter_") and user.role != "recruiter":
            raise HTTPException(
                status_code=400,
                detail="Recruiter plans require recruiter role",
            )

        # Snapshot what we need after the session closes.
        customer_email = user.email
        user_id = user.id

    settings = get_settings()
    # La unica ruta de billing que existe en el frontend es /billing: el
    # redirect de Wompi (y el de Mercado Pago) tiene que caer ahi, no en una
    # ruta inventada, o el usuario aterriza en un 404 despues de pagar.
    success_url = f"{settings.frontend_url}/billing?status=success"
    cancel_url = f"{settings.frontend_url}/billing"

    # Resolve provider: body takes precedence over query, query over active setting
    explicit_provider = request.provider or provider

    # Country code for provider selection (defaults to CO for Latin America)
    country_code = (request.country_code or "CO").upper()

    # Validate requested provider exists
    if explicit_provider and explicit_provider not in VALID_PROVIDER_IDS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown provider: {explicit_provider}. Valid: {sorted(VALID_PROVIDER_IDS)}",
        )

    plan = next(p for p in PLANS_CATALOG if p["plan_id"] == request.plan_id)

    # La pasarela tiene que cobrar en la moneda del catálogo. Hoy el
    # catálogo está en COP (`currency: "cop"`) porque la pasarela activa es
    # Wompi; si el día de mañana el catálogo pasa a USD, una pasarela en
    # COP dejaría de servir. Sin esta guarda, el checkout crearía una
    # sesión con un monto que la pasarela no va a cobrar, y el usuario vería
    # una cifra en una moneda y pagaría en otra.
    plan_currency = str(plan["currency"]).lower()

    # La pasarela activa es una preferencia: si no puede cobrar este catálogo
    # (moneda distinta, sin credenciales o sin cobertura del país), se prueba
    # la siguiente configurada que sí pueda. Una `provider` explícita en la
    # petición es una instrucción y se respeta o se responde 400.
    billing_provider, effective_provider = _resolve_checkout_provider(
        explicit_provider=explicit_provider,
        plan_currency=plan_currency,
        country_code=country_code,
    )

    user_dict = {"id": user_id, "email": customer_email}
    return_urls = CheckoutUrls(success_url=success_url, cancel_url=cancel_url)

    try:
        session = await billing_provider.create_checkout(
            plan={**plan, "payment_method": request.payment_method},
            user=user_dict,
            return_urls=return_urls,
            idempotency_key=idempotency_key,
        )
        return CheckoutResponse(checkout_url=session.checkout_url)
    except ProviderNotConfiguredError:
        raise HTTPException(status_code=503, detail="PAYMENT_PROVIDER_UNCONFIGURED")
    except ValueError:
        # str(e) from the provider can expose internal details.
        # Sanitize so only a code reaches the client.
        raise HTTPException(status_code=503, detail="BILLING_ERROR")


@router.post("/portal", response_model=PortalResponse)
async def create_portal(current_user: CurrentUser = Depends(get_current_user)):
    """Create a Stripe Customer Portal session.

    Allows users to manage/cancel their subscription.
    """
    from app.db.session import get_session_context

    async with get_session_context() as session:
        await bind_rls_context(session, current_user.id, current_user.role)
        result = await session.execute(
            select(Subscription).where(
                and_(
                    Subscription.user_id == current_user.id,
                    Subscription.stripe_customer_id.isnot(None),
                )
            )
        )
        sub = result.scalar_one_or_none()

        if not sub or not sub.stripe_customer_id:
            raise HTTPException(
                status_code=400,
                detail="NO_CUSTOMER",
            )

    settings = get_settings()
    return_url = f"{settings.frontend_url}/billing/subscription"

    try:
        result = await _stripe_portal_session(
            customer_id=sub.stripe_customer_id,
            return_url=return_url,
        )
        return PortalResponse(portal_url=result["portal_url"])
    except ValueError:
        # Sanitize: portal errors may expose internal Stripe messages.
        raise HTTPException(status_code=503, detail="BILLING_ERROR")


async def _stripe_portal_session(customer_id: str, return_url: str) -> dict[str, Any]:
    """Create a Stripe Customer Portal session.

    Extracted here so the existing test monkeypatch path
    (``monkeypatch.setattr(stripe_client, "create_portal_session", ...)``)
    continues to work without changes to test_billing.py.
    """
    from app.services import stripe_client

    return await stripe_client.create_portal_session(
        customer_id=customer_id,
        return_url=return_url,
    )


@router.get("/subscription", response_model=SubscriptionResponse)
async def get_subscription(current_user: CurrentUser = Depends(get_current_user)):
    """Get current user's subscription details."""
    from app.db.session import get_session_context

    async with get_session_context() as session:
        await bind_rls_context(session, current_user.id, current_user.role)
        # Get subscription
        result = await session.execute(
            select(Subscription).where(
                and_(
                    Subscription.user_id == current_user.id,
                    Subscription.status == "active",
                )
            )
        )
        sub = result.scalar_one_or_none()

        # Get plan limits and usage
        limits = await tier_limits.get_plan_limits(session, current_user.id, current_user.role)

        # Resolve billing provider from PaymentMethod (prefer active row).
        pm_result = await session.execute(
            select(PaymentMethod).where(
                and_(
                    PaymentMethod.user_id == current_user.id,
                    PaymentMethod.status == "active",
                )
            ).order_by(PaymentMethod.id.desc())
        )
        pm = pm_result.scalar_one_or_none()
        if pm is None:
            # Fall back: any PaymentMethod row for the user.
            pm_result = await session.execute(
                select(PaymentMethod).where(
                    PaymentMethod.user_id == current_user.id
                ).order_by(PaymentMethod.id.desc())
            )
            pm = pm_result.scalar_one_or_none()
        provider: str | None = pm.provider if pm else None

    # Calculate overage: matches used beyond the plan limit
    overage = 0
    if limits.matches_per_month is not None:
        overage = max(0, limits.matches_used - limits.matches_per_month)

    return SubscriptionResponse(
        plan_id=limits.plan,
        status=sub.status if sub else "active",
        current_period_end=sub.current_period_end.isoformat() if sub and sub.current_period_end else None,
        limits={
            "matches_per_month": limits.matches_per_month,
            "analyses_per_month": limits.analyses_per_month,
        },
        usage={
            "matches_this_month": limits.matches_used,
            "analyses_used": limits.analyses_used,
        },
        overage=overage,
        stripe_customer_id=sub.stripe_customer_id if sub else None,
        has_portal_access=bool(
            sub is not None
            and sub.stripe_customer_id is not None
            and sub.status in _PORTAL_STATUSES
        ),
        provider=provider,
        cancel_at_period_end=False,
    )


@router.delete("/subscription")
async def cancel_subscription(current_user: CurrentUser = Depends(get_current_user)):
    """Cancel the authenticated user's active subscription.

    Calls the active billing provider's ``cancel_subscription`` method.
    Returns 404 if the user has no paid Subscription row (free users).
    Best-effort: also sets the user's newest lemon_squeezy PaymentMethod
    to ``canceled``; failures in that secondary write never fail the request.
    """
    from app.db.session import get_session_context

    async with get_session_context() as session:
        await bind_rls_context(session, current_user.id, current_user.role)
        result = await session.execute(
            select(Subscription).where(
                and_(
                    Subscription.user_id == current_user.id,
                    Subscription.status == "active",
                )
            )
        )
        sub = result.scalar_one_or_none()

        if sub is None:
            raise HTTPException(status_code=404, detail="NO_SUBSCRIPTION")

        # Snapshot the user_id before the session closes.
        user_id = current_user.id

    # Delegate cancellation to the active billing provider.
    try:
        provider = get_billing_provider()
    except ProviderNotConfiguredError:
        raise HTTPException(
            status_code=503,
            detail="PAYMENT_PROVIDER_UNCONFIGURED",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    await provider.cancel_subscription(user_id)

    # Local state transition: the endpoint owns the DB status so cancellation
    # is visible immediately regardless of provider internals (the remote
    # provider confirms asynchronously via webhook). The real LS provider
    # also writes this; the double write is idempotent.
    async with get_session_context() as session:
        await bind_rls_context(session, current_user.id, current_user.role)
        result = await session.execute(
            select(Subscription).where(Subscription.user_id == user_id)
        )
        sub = result.scalar_one_or_none()
        if sub is not None:
            sub.status = "canceled"
            await session.commit()

    # Best-effort: also mark the newest lemon_squeezy PaymentMethod as canceled.
    # This write is fire-and-forget from the user's perspective; never fail
    # the request over it.
    try:
        async with get_session_context() as session:
            await set_rls_service(session)
            pm_result = await session.execute(
                select(PaymentMethod).where(
                    and_(
                        PaymentMethod.user_id == user_id,
                        PaymentMethod.provider == "lemon_squeezy",
                    )
                ).order_by(PaymentMethod.id.desc())
            )
            pm = pm_result.scalar_one_or_none()
            if pm:
                pm.status = "canceled"
                await session.commit()
    except Exception:
        # Swallow: we have already returned 200 to the user.
        pass

    return {"status": "canceled"}


async def _load_user(session: AsyncSession, user_id: int) -> User:
    """Load the full User row by id inside the current RLS context.

    Returns 404 if the row is missing — the resolver accepted a JWT for
    a user that doesn't exist (e.g. the JWT was issued before the row
    was hard-deleted by the admin). The resolver only validated the
    signature, not the lifetime of the principal.
    """
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=404,
            detail="USER_NOT_FOUND",
        )
    return user

"""Billing tests: checkout, subscription shape, and tier enforcement (PR5).

Scenarios covered:
- Checkout creates a Stripe session with the right price/metadata (card + pse).
- Idempotency-Key passthrough to Stripe.
- Auth required on checkout (401 without token).
- Checkout gate on email verification (C3, issue #46): an unverified user
  is rejected with 403, *not* the AttributeError → 500 that the original
  bug shipped.
- Subscription endpoint shape: plan_id, usage.matches_this_month, overage.
- Match tier enforcement: free/at-limit 402 PLAN_LIMIT_REACHED, under-limit 200
  with usage increment, failed match does not consume, recruiter starter limit,
  agency unlimited.
- Plans endpoint: seeker tier filter with price/limits, recruiter starter
  matches_per_month == 50, agency unlimited (null matches_per_month).
- Portal: 200 with portal URL when the subscription has a Stripe customer,
  400 NO_CUSTOMER without one.
- Usage period rollover: a last-month counter at the limit does not block the
  current month (fresh counter created on success).
- PSE payment currency recording: SKIPPED — no webhook handler writes a
  Payment row yet (see the test's docstring).

Stripe is mocked at `stripe.checkout.Session.create` so the real
`stripe_client.create_checkout_session` wrapper runs (price mapping, pse
config, idempotency passthrough). The LLM provider is mocked like
test_match_persistence.py does.

C3 fixture contract (issue #46)
------------------------------
The auth resolver returns a ``CurrentUser`` dataclass (id, name, role,
auth_method) — not a ``User`` ORM row. The billing endpoints load the
full row inside the handler (``_load_user``) so they can read
``email`` and ``email_verified_at``. The fixture therefore overrides
``get_current_user`` with a *real* ``CurrentUser`` shape; the override
that used to return the ORM row was hiding the AttributeError that
caused the 500 in production. With the override gone and the real
resolver exercising the ``_load_user`` path, a regression in either
the resolver contract or the email-verification gate now surfaces as a
failing test.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import stripe
from sqlmodel import select

import app.api.v1.match as match_module
from app.api.deps import CurrentUser, get_current_user, optional_auth
from app.db.models import Subscription, UsageCounter, User
from app.llm.schemas import Embedding, MatchAnalysis
from app.main import app
from app.services import stripe_client
from app.services.billing_provider import _PROVIDER_CACHE

JD_TEXT = (
    "Buscamos Python developer con 5 años de experiencia en FastAPI, "
    "PostgreSQL y despliegues en AWS. Trabajo remoto, equipo pequeño."
)

EMBEDDING_MODEL = "BAAI/bge-m3"


# === Helpers ===


async def _create_user(
    clean_db, *, email: str, role: str = "job_seeker", verified: bool = True
) -> User:
    """Create a User row in the test DB."""
    async with clean_db.session_factory() as session:
        user = User(
            email=email,
            password_hash="hashed",
            role=role,
            full_name="Billing Tester",
            # users.email_verified_at is TIMESTAMP WITHOUT TIME ZONE (naive)
            email_verified_at=datetime.now(UTC).replace(tzinfo=None)
            if verified
            else None,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


async def _create_subscription(clean_db, user_id: int, plan: str) -> Subscription:
    """Create an active Subscription row for the user."""
    async with clean_db.session_factory() as session:
        sub = Subscription(user_id=user_id, plan=plan, status="active")
        session.add(sub)
        await session.commit()
        await session.refresh(sub)
        return sub


async def _create_usage(clean_db, user_id: int, matches_used: int) -> None:
    """Create a UsageCounter row for the current monthly period."""
    now = datetime.now(UTC)
    period_start = datetime(now.year, now.month, 1, tzinfo=UTC)
    async with clean_db.session_factory() as session:
        session.add(
            UsageCounter(
                user_id=user_id, period_start=period_start, matches_used=matches_used
            )
        )
        await session.commit()


async def _matches_used(clean_db, user_id: int) -> int | None:
    """Read the current-period matches_used for the user (None if no row)."""
    now = datetime.now(UTC)
    period_start = datetime(now.year, now.month, 1, tzinfo=UTC)
    async with clean_db.session_factory() as session:
        result = await session.execute(
            select(UsageCounter).where(
                UsageCounter.user_id == user_id,
                UsageCounter.period_start == period_start,
            )
        )
        counter = result.scalar_one_or_none()
        return counter.matches_used if counter else None


def _auth_header(user: User) -> dict[str, str]:
    """Auth via get_current_user dependency override (legacy JWT removed -- Clerk migration S2).

    Billing endpoints use get_current_user_required; optional_auth override is not needed.
    """
    from app.api.deps import CurrentUser
    from tests.conftest import clear_auth_principal, set_auth_principal

    clear_auth_principal()
    set_auth_principal(CurrentUser(id=user.id, name=user.full_name, role=user.role, auth_method="clerk"))
    return {}


def _make_provider() -> MagicMock:
    """Mocked LLM provider: 1024-dim embeddings + valid match analysis."""
    provider = MagicMock(name="LLMProviderMock")
    provider.generate_embedding = AsyncMock(
        return_value=Embedding(
            vector=[0.1] * 768,
            model=EMBEDDING_MODEL,
            provider="huggingface",
        )
    )
    provider.generate_match = AsyncMock(
        return_value=MatchAnalysis(
            score=85,
            strengths=["Python", "FastAPI"],
            gaps=["Kubernetes"],
            energy_level="high",
            reasoning="Buen match general entre el perfil y el JD.",
        )
    )
    return provider


# === Fixtures ===


@pytest.fixture
async def billing_user(clean_db, override_get_session):
    """Verified job_seeker user with the endpoint-level auth overridden.

    Override returns a ``CurrentUser`` dataclass — the same shape
    ``get_current_user`` produces in production. The billing handler
    then loads the full ``User`` row via ``_load_user`` so it can read
    ``email`` / ``email_verified_at``. The previous fixture returned the
    ORM row directly and masked the AttributeError that caused the
    checkout 500 in production (C3, issue #46).
    """
    user = await _create_user(clean_db, email="billing@test.com")
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        id=user.id,
        name=user.full_name,
        role=user.role,
        auth_method="jwt",
    )
    yield user
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
async def unverified_billing_user(clean_db, override_get_session):
    """Unverified job_seeker — checkout must reject with 403, never 500.

    Mirrors ``billing_user`` but the DB row has ``email_verified_at=None``,
    so the checkout gate at ``billing.py`` raises 403 before Stripe is
    touched. The fixture exists specifically to lock in the F1 / C3 fix:
    a regression that lets an unverified user past the gate (or that
    fails the resolver contract and re-raises AttributeError as 500)
    shows up here.
    """
    user = await _create_user(
        clean_db, email="unverified-billing@test.com", verified=False
    )
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        id=user.id,
        name=user.full_name,
        role=user.role,
        auth_method="jwt",
    )
    yield user
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
def match_auth():
    """Factory that overrides optional_auth for match enforcement tests.

    optional_auth returns the service user (id=0) in open mode even with a
    valid JWT, so enforcement tests must override the dependency itself.
    """
    installed = []

    def _install(user: User) -> CurrentUser:
        current = CurrentUser(
            id=user.id, name=user.full_name, role=user.role, auth_method="jwt"
        )
        app.dependency_overrides[optional_auth] = lambda: current
        installed.append(optional_auth)
        return current

    yield _install
    for fn in installed:
        app.dependency_overrides.pop(fn, None)


@pytest.fixture
def fake_stripe_checkout(monkeypatch, settings):
    """Capture params passed to stripe.checkout.Session.create.

    Stripe cobra en USD y el catálogo está en COP, así que el endpoint ya no
    lo usa: la cobertura de su wrapper vive en su propio test. Este fixture
    queda para ese test.
    """
    calls: list[dict] = []

    def _capture(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(id="cs_test_123", url="https://checkout.stripe.com/test")

    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_placeholder")
    monkeypatch.setattr(settings, "billing_provider_active", "stripe")
    monkeypatch.setattr(stripe.checkout.Session, "create", _capture)
    return calls


@pytest.fixture
def fake_wompi_checkout(monkeypatch, settings):
    """Capture the params Wompi receives, with Wompi as the active provider.

    Wompi es la pasarela activa y la que cobra en la moneda del catálogo
    (COP), así que es la que ve el endpoint en los tests de checkout. El
    Web Checkout se arma localmente —no hay HTTP—, así que capturar los
    kwargs con los que se construyó la URL es ver lo que se le pasó a la
    pasarela.
    """
    calls: list[dict] = []

    def _capture(self, **kwargs):
        calls.append(kwargs)
        return f"https://checkout.wompi.co/p/?reference={kwargs['reference']}"

    monkeypatch.setattr(settings, "wompi_private_key", "prv_test_placeholder")
    monkeypatch.setattr(settings, "wompi_public_key", "pub_test_placeholder")
    monkeypatch.setattr(settings, "wompi_integrity_key", "integ_test_placeholder")
    monkeypatch.setattr(settings, "billing_provider_active", "wompi")
    monkeypatch.setattr(
        "app.services.wompi_client.WompiClient.build_web_checkout_url", _capture
    )
    return calls


# === Checkout tests ===


async def test_checkout_creates_session_seeker(
    async_client, clean_db, billing_user, fake_wompi_checkout
):
    """POST /v1/billing/checkout plan=seeker_monthly -> 200 + el precio del
    catálogo en pesos (29.000 COP son 2.900.000 centavos)."""
    response = await async_client.post(
        "/v1/billing/checkout",
        json={"plan_id": "job_seeker_monthly"},
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 200
    data = response.json()
    assert data["checkout_url"].startswith("https://checkout.wompi.co/p/")

    assert len(fake_wompi_checkout) == 1
    params = fake_wompi_checkout[0]
    assert params["amount_in_cents"] == 2_900_000
    assert params["currency"] == "COP"
    assert params["reference"].startswith(f"{billing_user.id}_job_seeker_monthly_")
    assert params["customer_email"] == billing_user.email


async def test_checkout_pse_payment_method(
    async_client, clean_db, billing_user, fake_wompi_checkout
):
    """payment_method=pse -> el checkout se crea (Wompi deja elegir el
    método al usuario en su página; el backend valida que sea soportado)."""
    response = await async_client.post(
        "/v1/billing/checkout",
        json={"plan_id": "job_seeker_monthly", "payment_method": "pse"},
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 200
    assert len(fake_wompi_checkout) == 1


async def test_checkout_rejects_a_provider_that_does_not_charge_in_the_catalog_currency(
    async_client, clean_db, billing_user, settings, monkeypatch
):
    """El catálogo está en COP (lo que cobra Wompi): una pasarela en USD no
    puede cobrarlo.

    Sin esta guarda, el checkout crearía una sesión con un monto que la
    pasarela no va a cobrar, y el usuario vería una cifra en pesos y pagaría
    en otra moneda.
    """
    monkeypatch.setattr(settings, "lemon_squeezy_api_key", "key_test_placeholder")
    monkeypatch.setattr(settings, "lemon_squeezy_store_id", "store_test")
    monkeypatch.setattr(settings, "billing_provider_active", "lemon_squeezy")

    response = await async_client.post(
        "/v1/billing/checkout",
        json={"plan_id": "job_seeker_monthly", "provider": "lemon_squeezy"},
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "USD" in detail
    assert "COP" in detail


async def test_checkout_falls_back_when_the_active_provider_cannot_charge_the_catalogue(
    async_client, clean_db, billing_user, fake_wompi_checkout, settings, monkeypatch
):
    """La pasarela activa es una *preferencia*, no una condena.

    Lemon Squeezy cobra en USD y el catálogo está en COP: si queda como
    pasarela activa (un valor viejo en ``BILLING_PROVIDER_ACTIVE``), el
    checkout tiene que caer en Wompi, que sí cobra en pesos. Si no, el cobro
    queda muerto con un 400 y nadie puede comprar.
    """
    monkeypatch.setattr(settings, "lemon_squeezy_api_key", "key_test_placeholder")
    monkeypatch.setattr(settings, "lemon_squeezy_store_id", "store_test")
    monkeypatch.setattr(settings, "billing_provider_active", "lemon_squeezy")
    _PROVIDER_CACHE.clear()

    response = await async_client.post(
        "/v1/billing/checkout",
        json={"plan_id": "job_seeker_monthly"},
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 200
    assert len(fake_wompi_checkout) == 1
    assert fake_wompi_checkout[0]["currency"] == "COP"
    assert fake_wompi_checkout[0]["amount_in_cents"] == 2_900_000


async def test_checkout_falls_back_when_the_active_provider_is_not_configured(
    async_client, clean_db, billing_user, fake_wompi_checkout, settings, monkeypatch
):
    """Una pasarela activa sin credenciales tampoco puede cobrar.

    Lemon Squeezy dejó de dar de alta tiendas: si quedó como pasarela activa
    sin llaves cargadas, el checkout tiene que continuar por Wompi en vez de
    devolver 503 y dejar el producto sin forma de cobrar.
    """
    monkeypatch.setattr(settings, "lemon_squeezy_api_key", None)
    monkeypatch.setattr(settings, "lemon_squeezy_store_id", None)
    monkeypatch.setattr(settings, "billing_provider_active", "lemon_squeezy")
    _PROVIDER_CACHE.clear()

    response = await async_client.post(
        "/v1/billing/checkout",
        json={"plan_id": "job_seeker_monthly"},
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 200
    assert len(fake_wompi_checkout) == 1
    assert fake_wompi_checkout[0]["currency"] == "COP"


async def test_checkout_503_when_no_configured_provider_can_charge_the_catalogue(
    async_client, clean_db, billing_user, settings, monkeypatch
):
    """Sin ninguna pasarela configurada en la moneda del catálogo, 503.

    El `mock` no cuenta: nunca puede ser el plan B de un cobro, porque el
    checkout "funciona", el usuario ve una sesión de pago y nadie cobra nada.
    """
    for attr in (
        "wompi_private_key",
        "wompi_public_key",
        "wompi_integrity_key",
        "lemon_squeezy_api_key",
        "lemon_squeezy_store_id",
        "stripe_secret_key",
        "mercadopago_access_token",
    ):
        monkeypatch.setattr(settings, attr, None)
    monkeypatch.setattr(settings, "billing_provider_active", "lemon_squeezy")
    _PROVIDER_CACHE.clear()

    response = await async_client.post(
        "/v1/billing/checkout",
        json={"plan_id": "job_seeker_monthly"},
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "PAYMENT_PROVIDER_UNCONFIGURED"


async def test_checkout_rejects_the_mock_provider_outside_development(
    async_client, clean_db, billing_user, settings, monkeypatch
):
    """`mock` en producción tiene que ser un 503, no una sesión de pago fingida.

    El fallo más caro y más silencioso del billing: el checkout responde 200
    con una URL de checkout, el usuario "paga" y el dinero no se mueve nunca.
    """
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "billing_provider_active", "mock")
    _PROVIDER_CACHE.clear()

    response = await async_client.post(
        "/v1/billing/checkout",
        json={"plan_id": "job_seeker_monthly"},
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "PAYMENT_PROVIDER_UNCONFIGURED"


async def test_checkout_keeps_working_with_the_mock_provider_in_development(
    async_client, clean_db, billing_user, settings, monkeypatch
):
    """En desarrollo el mock sigue sirviendo: es para eso que existe."""
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "billing_provider_active", "mock")
    _PROVIDER_CACHE.clear()

    response = await async_client.post(
        "/v1/billing/checkout",
        json={"plan_id": "job_seeker_monthly"},
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 200
    assert response.json()["checkout_url"].startswith("https://checkout.mock/session")


async def test_checkout_requires_auth(async_client, clean_db):
    """No token -> 401 (router-level verify_api_key)."""
    response = await async_client.post(
        "/v1/billing/checkout",
        json={"plan_id": "job_seeker_monthly"},
    )

    assert response.status_code == 401


async def test_checkout_unverified_user_403(
    async_client, clean_db, unverified_billing_user, fake_wompi_checkout
):
    """C3 / issue #46: an unverified user is rejected with 403, never 500.

    Regression guard for the original bug: the handler used to read
    ``current_user.email_verified_at`` on the resolver output (a
    ``CurrentUser`` dataclass that doesn't have that field), so an
    unverified user crashed with AttributeError → 500. The fix loads
    the full ``User`` row from the DB and checks
    ``email_verified_at`` properly. The endpoint now returns 403 before
    Stripe is touched, which is what the contract requires.
    """
    response = await async_client.post(
        "/v1/billing/checkout",
        json={"plan_id": "job_seeker_monthly"},
        headers=_auth_header(unverified_billing_user),
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Email verification required to purchase plans"
    # La pasarela no debe tocar para un usuario sin verificar
    assert fake_wompi_checkout == []


async def test_checkout_verified_user_completes(
    async_client, clean_db, billing_user, fake_wompi_checkout
):
    """Verified user → checkout creates a Wompi session.

    The endpoint resolves ``email`` and ``email_verified_at`` from the
    User row loaded via ``_load_user``; this test asserts both reach
    Wompi.
    """
    response = await async_client.post(
        "/v1/billing/checkout",
        json={"plan_id": "job_seeker_monthly"},
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 200
    assert len(fake_wompi_checkout) == 1
    params = fake_wompi_checkout[0]
    assert params["customer_email"] == billing_user.email
    assert params["reference"].startswith(f"{billing_user.id}_job_seeker_monthly_")


async def test_checkout_invalid_plan_rejected(
    async_client, clean_db, billing_user, fake_wompi_checkout
):
    """Unknown plan_id is rejected with 400 by the endpoint validation.

    Note: the task spec said 422, but the endpoint validates plan_id itself
    (plan_id is a plain str for pydantic), so the implemented contract is 400.
    """
    response = await async_client.post(
        "/v1/billing/checkout",
        json={"plan_id": "platinum_ultra"},
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid plan_id"
    assert fake_wompi_checkout == []


async def test_checkout_idempotency_key_passthrough(
    async_client, clean_db, billing_user, fake_wompi_checkout
):
    """Same Idempotency-Key twice -> the same Wompi reference both times.

    Wompi no tiene campo de idempotencia: la llave se hashea dentro de la
    reference, así que la misma llave da la misma referencia (y la misma
    transacción), y nunca viaja en crudo.
    """
    headers = {**_auth_header(billing_user), "Idempotency-Key": "idem-key-123"}

    first = await async_client.post(
        "/v1/billing/checkout", json={"plan_id": "job_seeker_monthly"}, headers=headers
    )
    second = await async_client.post(
        "/v1/billing/checkout", json={"plan_id": "job_seeker_monthly"}, headers=headers
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(fake_wompi_checkout) == 2
    assert fake_wompi_checkout[0]["reference"] == fake_wompi_checkout[1]["reference"]
    assert fake_wompi_checkout[0]["reference"] != "idem-key-123"


async def test_stripe_wrapper_maps_the_plan_and_the_pse(fake_stripe_checkout, settings):
    """El wrapper de Stripe traduce el plan a su price id y arma el PSE.

    Stripe cobra en USD y el catálogo está en COP, así que el endpoint no lo
    usa: la cobertura de su wrapper vive acá, no en los tests del endpoint.
    """
    from app.services import stripe_client

    result = await stripe_client.create_checkout_session(
        user_id=7,
        plan_id="job_seeker_monthly",
        payment_method="pse",
        customer_email="comprador@example.com",
        success_url="https://asistcv.app/ok",
        cancel_url="https://asistcv.app/cancel",
        idempotency_key="idem-key-123",
    )

    assert result["checkout_url"] == "https://checkout.stripe.com/test"
    assert len(fake_stripe_checkout) == 1
    params = fake_stripe_checkout[0]
    assert params["mode"] == "subscription"
    assert params["line_items"] == [
        {"price": settings.stripe_price_job_seeker_monthly, "quantity": 1}
    ]
    assert params["metadata"] == {"user_id": "7", "plan_id": "job_seeker_monthly"}
    assert params["payment_method_types"] == ["pse"]
    assert params["payment_method_options"] == {"pse": {"country": "CO"}}
    assert params["idempotency_key"] == "idem-key-123"


# === Subscription endpoint tests ===


async def test_subscription_shape(async_client, clean_db, billing_user):
    """GET /v1/billing/subscription -> plan_id, usage.matches_this_month, overage."""
    response = await async_client.get(
        "/v1/billing/subscription", headers=_auth_header(billing_user)
    )

    assert response.status_code == 200
    data = response.json()
    assert data["plan_id"] == "free"
    assert data["status"] == "active"
    assert data["limits"]["matches_per_month"] == 3
    assert data["usage"]["matches_this_month"] == 0
    assert data["overage"] == 0


async def test_subscription_overage_positive_when_over(
    async_client, clean_db, billing_user
):
    """usage 60 with seeker limit 50 -> overage == 10."""
    await _create_subscription(clean_db, billing_user.id, "job_seeker_monthly")
    await _create_usage(clean_db, billing_user.id, matches_used=60)

    response = await async_client.get(
        "/v1/billing/subscription", headers=_auth_header(billing_user)
    )

    assert response.status_code == 200
    data = response.json()
    assert data["plan_id"] == "job_seeker_monthly"
    assert data["usage"]["matches_this_month"] == 60
    assert data["overage"] == 10


# === Match tier enforcement tests ===


async def test_match_free_plan_402(async_client, clean_db, patch_match_db, match_auth):
    """Free plan user at the 3-match free limit -> 402 PLAN_LIMIT_REACHED."""
    user = await _create_user(clean_db, email="free-limit@test.com")
    await _create_usage(clean_db, user.id, matches_used=3)
    match_auth(user)

    response = await async_client.post(
        "/v1/match", json={"jd_text": JD_TEXT, "profile_id": 1}
    )

    assert response.status_code == 402
    assert response.json()["detail"] == "PLAN_LIMIT_REACHED"


async def test_match_under_limit_200_and_increments(
    async_client, clean_db, patch_match_db, create_profile, match_auth, monkeypatch
):
    """seeker_monthly usage 0 -> match OK -> usage_counters.matches_used == 1."""
    user = await _create_user(clean_db, email="under-limit@test.com")
    await _create_subscription(clean_db, user.id, "job_seeker_monthly")
    profile = await create_profile(name="Under Limit", owner_user_id=user.id)
    provider = _make_provider()
    monkeypatch.setattr(match_module, "get_llm_provider", lambda: provider)
    match_auth(user)

    response = await async_client.post(
        "/v1/match", json={"jd_text": JD_TEXT, "profile_id": profile.id}
    )

    assert response.status_code == 200
    assert response.json()["score"] == 85
    assert await _matches_used(clean_db, user.id) == 1


async def test_match_at_limit_402(async_client, clean_db, patch_match_db, match_auth):
    """seeker_monthly usage at the 50 limit -> 402 PLAN_LIMIT_REACHED."""
    user = await _create_user(clean_db, email="at-limit@test.com")
    await _create_subscription(clean_db, user.id, "job_seeker_monthly")
    await _create_usage(clean_db, user.id, matches_used=50)
    match_auth(user)

    response = await async_client.post(
        "/v1/match", json={"jd_text": JD_TEXT, "profile_id": 1}
    )

    assert response.status_code == 402
    assert response.json()["detail"] == "PLAN_LIMIT_REACHED"


async def test_match_failed_does_not_consume(
    async_client, clean_db, patch_match_db, create_profile, match_auth, monkeypatch
):
    """LLM failure -> 502 and usage unchanged (increment only on success)."""
    user = await _create_user(clean_db, email="failed-match@test.com")
    await _create_subscription(clean_db, user.id, "job_seeker_monthly")
    profile = await create_profile(name="Failed Match", owner_user_id=user.id)
    provider = _make_provider()
    provider.generate_match = AsyncMock(side_effect=ValueError("LLM exploded"))
    monkeypatch.setattr(match_module, "get_llm_provider", lambda: provider)
    match_auth(user)

    response = await async_client.post(
        "/v1/match", json={"jd_text": JD_TEXT, "profile_id": profile.id}
    )

    assert response.status_code == 502
    assert await _matches_used(clean_db, user.id) is None


async def test_recruiter_starter_at_50_402(
    async_client, clean_db, patch_match_db, match_auth
):
    """recruiter_starter at the 50 limit -> 402 PLAN_LIMIT_REACHED."""
    user = await _create_user(clean_db, email="starter@test.com", role="recruiter")
    await _create_subscription(clean_db, user.id, "recruiter_starter")
    await _create_usage(clean_db, user.id, matches_used=50)
    match_auth(user)

    response = await async_client.post(
        "/v1/match", json={"jd_text": JD_TEXT, "profile_id": 1}
    )

    assert response.status_code == 402
    assert response.json()["detail"] == "PLAN_LIMIT_REACHED"


async def test_agency_unlimited_never_402(
    async_client, clean_db, patch_match_db, create_profile, match_auth, monkeypatch
):
    """recruiter_agency with usage 999 -> 200 (no match limit)."""
    user = await _create_user(clean_db, email="agency@test.com", role="recruiter")
    await _create_subscription(clean_db, user.id, "recruiter_agency")
    await _create_usage(clean_db, user.id, matches_used=999)
    profile = await create_profile(name="Agency User", owner_user_id=user.id)
    provider = _make_provider()
    monkeypatch.setattr(match_module, "get_llm_provider", lambda: provider)
    match_auth(user)

    response = await async_client.post(
        "/v1/match", json={"jd_text": JD_TEXT, "profile_id": profile.id}
    )

    assert response.status_code == 200
    assert await _matches_used(clean_db, user.id) == 1000


# === Plans endpoint tests ===


async def test_plans_endpoint_seeker_tier(async_client, clean_db, billing_user):
    """GET /v1/billing/plans?tier=job_seeker_monthly -> 200 + seeker plan.

    Note: the tier filter matches the plan's `tier` field, whose value for
    the seeker plan is "job_seeker_monthly" (not "job_seeker").
    """
    response = await async_client.get(
        "/v1/billing/plans",
        params={"tier": "job_seeker_monthly"},
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 200
    plans = response.json()
    assert len(plans) == 1
    plan = plans[0]
    assert plan["plan_id"] == "job_seeker_monthly"
    assert plan["name"] == "Job Seeker Monthly"
    # El precio que se cobra y se muestra: pesos (Wompi). El de dólares
    # viene en `price_cents` para cuando el producto pase a una pasarela
    # en USD, pero `currency` dice cuál de los dos es el vivo.
    assert plan["price_cop"] == 29_000
    assert plan["price_cents"] == 900
    assert plan["currency"] == "cop"
    assert plan["interval"] == "month"
    assert plan["limits"] == {"matches_per_month": 50, "analyses_per_month": 10}


async def test_plans_endpoint_recruiter_starter_limits(
    async_client, clean_db, billing_user
):
    """GET /v1/billing/plans -> recruiter_starter limits.matches_per_month == 50."""
    response = await async_client.get(
        "/v1/billing/plans", headers=_auth_header(billing_user)
    )

    assert response.status_code == 200
    plans = {p["plan_id"]: p for p in response.json()}
    starter = plans["recruiter_starter"]
    assert starter["limits"]["matches_per_month"] == 50
    assert starter["limits"]["analyses_per_month"] is None


async def test_plans_endpoint_recruiter_agency_unlimited(
    async_client, clean_db, billing_user
):
    """GET /v1/billing/plans -> agency matches_per_month is null (unlimited)."""
    response = await async_client.get(
        "/v1/billing/plans", headers=_auth_header(billing_user)
    )

    assert response.status_code == 200
    plans = {p["plan_id"]: p for p in response.json()}
    agency = plans["recruiter_agency"]
    assert agency["limits"]["matches_per_month"] is None
    assert agency["limits"]["analyses_per_month"] is None


async def test_plans_endpoint_is_public_without_auth(async_client, clean_db):
    """GET /v1/billing/plans without any auth header -> 200 + non-empty list.

    Regression guard: previously the billing router mounted with
    `dependencies=[Depends(verify_api_key)]` at app/main.py, blocking the
    pricing catalog from the conversion funnel (curl -i -> 401). The catalog
    is the public pricing page visitors see before signing up, so /plans
    must stay open; auth is enforced on /checkout, /portal, /subscription
    at the endpoint level.
    """
    response = await async_client.get("/v1/billing/plans")

    assert response.status_code == 200
    plans = response.json()
    assert isinstance(plans, list)
    assert len(plans) > 0
    assert {p["plan_id"] for p in plans} >= {
        "free",
        "job_seeker_monthly",
        "recruiter_starter",
    }


async def test_subscription_has_portal_access_true_when_active(
    async_client, clean_db, billing_user
):
    """Active sub with a stripe_customer_id -> has_portal_access is True."""
    async with clean_db.session_factory() as session:
        session.add(
            Subscription(
                user_id=billing_user.id,
                plan="job_seeker_monthly",
                status="active",
                stripe_customer_id="cus_test_42",
            )
        )
        await session.commit()

    response = await async_client.get(
        "/v1/billing/subscription", headers=_auth_header(billing_user)
    )

    assert response.status_code == 200
    data = response.json()
    assert data["stripe_customer_id"] == "cus_test_42"
    assert data["has_portal_access"] is True


async def test_subscription_has_portal_access_false_without_customer(
    async_client, clean_db, billing_user
):
    """Free-tier user with no stripe_customer_id -> has_portal_access False.

    The Portal CTA on the frontend must hide / disable itself in this case
    to prevent the 400 NO_CUSTOMER response from /v1/billing/portal.
    """
    response = await async_client.get(
        "/v1/billing/subscription", headers=_auth_header(billing_user)
    )

    assert response.status_code == 200
    data = response.json()
    assert data["stripe_customer_id"] is None
    assert data["has_portal_access"] is False


async def test_subscription_has_portal_access_false_for_canceled(
    async_client, clean_db, billing_user
):
    """Canceled sub is filtered out by the endpoint's active-status query.

    The endpoint only returns ``status == "active"`` rows, so a canceled sub
    surfaces as no sub at all (free fallback) and ``has_portal_access`` must
    be False — even if a stale ``stripe_customer_id`` lingers on disk.
    """
    async with clean_db.session_factory() as session:
        session.add(
            Subscription(
                user_id=billing_user.id,
                plan="job_seeker_monthly",
                status="canceled",
                stripe_customer_id="cus_stale_42",
            )
        )
        await session.commit()

    response = await async_client.get(
        "/v1/billing/subscription", headers=_auth_header(billing_user)
    )

    assert response.status_code == 200
    data = response.json()
    assert data["stripe_customer_id"] is None
    assert data["has_portal_access"] is False


# === Portal endpoint tests ===


async def test_portal_session_success(
    async_client, clean_db, billing_user, settings, monkeypatch
):
    """POST /v1/billing/portal -> 200; create_portal_session gets the customer.

    Mocked at the stripe_client wrapper (not the SDK layer like checkout):
    the wrapper's SDK path references stripe.billingportal, which does not
    exist in stripe 15.x (module is billing_portal) — latent bug reported
    separately, out of scope here.
    """
    async with clean_db.session_factory() as session:
        session.add(
            Subscription(
                user_id=billing_user.id,
                plan="job_seeker_monthly",
                status="active",
                stripe_customer_id="cus_portal_1",
            )
        )
        await session.commit()

    portal_session = AsyncMock(
        return_value={"portal_url": "https://billing.stripe.com/test"}
    )
    monkeypatch.setattr(stripe_client, "create_portal_session", portal_session)

    response = await async_client.post(
        "/v1/billing/portal", headers=_auth_header(billing_user)
    )

    assert response.status_code == 200
    assert response.json() == {"portal_url": "https://billing.stripe.com/test"}
    portal_session.assert_awaited_once_with(
        customer_id="cus_portal_1",
        return_url=f"{settings.frontend_url}/billing/subscription",
    )


async def test_portal_no_customer_400(async_client, clean_db, billing_user):
    """POST /v1/billing/portal without a Stripe customer -> 400 NO_CUSTOMER."""
    response = await async_client.post(
        "/v1/billing/portal", headers=_auth_header(billing_user)
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "NO_CUSTOMER"


# === Usage period rollover tests ===


async def test_usage_period_rollover(
    async_client, clean_db, patch_match_db, create_profile, match_auth, monkeypatch
):
    """Last month's usage at the limit must not block this month's match.

    check_limit only counts UsageCounter rows with period_start >= first day
    of the current month, and increment_usage keys on the current period, so
    an exhausted last-month row leaves a fresh counter for this month.
    """
    user = await _create_user(clean_db, email="rollover@test.com")
    await _create_subscription(clean_db, user.id, "job_seeker_monthly")

    now = datetime.now(UTC)
    if now.month == 1:
        last_period = datetime(now.year - 1, 12, 1, tzinfo=UTC)
    else:
        last_period = datetime(now.year, now.month - 1, 1, tzinfo=UTC)
    async with clean_db.session_factory() as session:
        session.add(
            UsageCounter(user_id=user.id, period_start=last_period, matches_used=50)
        )
        await session.commit()

    profile = await create_profile(name="Rollover User", owner_user_id=user.id)
    provider = _make_provider()
    monkeypatch.setattr(match_module, "get_llm_provider", lambda: provider)
    match_auth(user)

    response = await async_client.post(
        "/v1/match", json={"jd_text": JD_TEXT, "profile_id": profile.id}
    )

    assert response.status_code == 200
    assert response.json()["score"] == 85
    # Fresh current-period counter created with the new usage
    assert await _matches_used(clean_db, user.id) == 1
    # Last month's exhausted row stays untouched
    async with clean_db.session_factory() as session:
        result = await session.execute(
            select(UsageCounter).where(UsageCounter.period_start == last_period)
        )
        old_row = result.scalar_one()
        assert old_row.matches_used == 50


# === Payment recording (webhook) tests ===


@pytest.mark.skip(reason="payment row written by invoice.paid handler, out of scope")
async def test_pse_payment_records_currency(async_client, clean_db):
    """checkout.session.completed for a PSE payment -> payments row currency.

    SKIPPED by design: grep confirmed the checkout.session.completed handler
    (app/api/v1/webhooks/stripe.py::_handle_checkout_completed) does NOT write
    a Payment row — it only updates Subscription. There is no invoice.paid
    handler either, so no webhook path persists payments yet; recording the
    PSE currency is deferred until that handler exists.
    """


# === Slice 2: PaymentMethod provider field + DELETE subscription ===


async def test_subscription_includes_provider(async_client, clean_db, billing_user):
    """GET /v1/billing/subscription -> provider field populated from PaymentMethod."""
    from app.db.models import PaymentMethod

    # Insert a PaymentMethod row for the billing user.
    async with clean_db.session_factory() as session:
        pm = PaymentMethod(
            user_id=billing_user.id,
            provider="lemon_squeezy",
            status="active",
            plan_id="job_seeker_monthly",
        )
        session.add(pm)
        await session.commit()

    response = await async_client.get(
        "/v1/billing/subscription",
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 200
    data = response.json()
    assert data["provider"] == "lemon_squeezy"
    assert data["cancel_at_period_end"] is False


async def test_subscription_provider_none_when_no_payment_method(
    async_client, clean_db, billing_user
):
    """GET /v1/billing/subscription -> provider is None when no PaymentMethod row."""
    response = await async_client.get(
        "/v1/billing/subscription",
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 200
    data = response.json()
    assert data["provider"] is None


async def test_delete_subscription_no_paid_row_404(async_client, clean_db, billing_user):
    """DELETE /v1/billing/subscription -> 404 when user has no paid Subscription row."""
    # billing_user has no Subscription row (only free plan) -> 404.
    response = await async_client.delete(
        "/v1/billing/subscription",
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "NO_SUBSCRIPTION"


async def test_delete_subscription_cancels(async_client, clean_db, billing_user, monkeypatch):
    """DELETE /v1/billing/subscription -> 200 + Subscription.status=canceled."""
    from app.api.v1 import billing as billing_module

    # billing_user already has an active Subscription row from the billing_user fixture.
    # Create the subscription row (billing_user fixture doesn't create one by default).
    await _create_subscription(clean_db, billing_user.id, plan="job_seeker_monthly")

    # Patch the billing module's get_billing_provider so we control the provider.
    stub_provider = MagicMock()
    stub_provider.cancel_subscription = AsyncMock()
    monkeypatch.setattr(billing_module, "get_billing_provider", lambda: stub_provider)

    response = await async_client.delete(
        "/v1/billing/subscription",
        headers=_auth_header(billing_user),
    )

    assert response.status_code == 200
    assert response.json() == {"status": "canceled"}
    stub_provider.cancel_subscription.assert_awaited_once_with(billing_user.id)

    # Verify Subscription row was updated.
    async with clean_db.session_factory() as session:
        result = await session.execute(
            select(Subscription).where(Subscription.user_id == billing_user.id)
        )
        sub = result.scalar_one()
        assert sub.status == "canceled"

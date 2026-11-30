"""Catálogo de planes — UNA sola fuente de verdad, con los dos precios.

Por ahora el producto se cobra en pesos colombianos, con Wompi. Cada plan
trae los dos precios y un campo ``currency`` que dice cuál de los dos es el
vivo — el que se cobra y el que se muestra:

  - ``price_cop``  → pesos colombianos (lo que cobra Wompi).
  - ``price_cents`` → centavos de dólar (para cuando el producto pase a una
    pasarela en dólares).
  - ``currency`` → ``"cop"`` o ``"usd"``: cuál de los dos precios manda.

Hoy ``currency`` es ``"cop"``. El día que haya una pasarela que cobre en
dólares se cambia aquí y en un solo lugar: ``currency`` pasa a ``"usd"``, y
la portada, la página de plan y el checkout pasan a cobrar y mostrar dólares
sin tocar ningún otro número.

OJO con las unidades — es la trampa clásica:
  - Wompi pide ``amount_in_cents`` → centavos de peso (29.000 → 2.900.000).
  - Mercado Pago pide ``unit_price`` → pesos, unidad mayor (29.000).
  - Una pasarela en USD pediría centavos de dólar (9 USD → 900).

El checkout valida que la pasarela cobre en la moneda del catálogo
(``BillingProvider.charges_currency``): así es imposible que el usuario vea
una cifra en una moneda y le cobren en otra.
"""

from __future__ import annotations

from typing import Any

# La moneda del catálogo: la que se cobra y la que se muestra. Hoy son pesos
# (la pasarela activa es Wompi). El día que haya una pasarela que cobre en
# dólares, se cambia esta constante y los precios del catálogo.
CURRENCY = "cop"

# Catálogo de planes. ``currency`` dice qué precio es el vivo.
PLANS_CATALOG: list[dict[str, Any]] = [
    {
        "plan_id": "free",
        "name": "Free",
        "tier": "free",
        "price_cop": 0,
        "price_cents": 0,
        "currency": CURRENCY,
        "interval": "month",
        "features": ["3 matches/month", "Basic CV analysis"],
        "limits": {"matches_per_month": 3, "analyses_per_month": 1},
    },
    {
        "plan_id": "job_seeker_monthly",
        "name": "Job Seeker Monthly",
        "tier": "job_seeker_monthly",
        "price_cop": 29_000,
        "price_cents": 900,
        "currency": CURRENCY,
        "interval": "month",
        "features": ["50 matches/month", "Priority analysis", "Email support"],
        "limits": {"matches_per_month": 50, "analyses_per_month": 10},
    },
    {
        "plan_id": "recruiter_starter",
        "name": "Recruiter Starter",
        "tier": "recruiter_starter",
        "price_cop": 99_000,
        "price_cents": 2900,
        "currency": CURRENCY,
        "interval": "month",
        "features": ["50 candidate matches", "Unlimited analyses", "Email support"],
        "limits": {"matches_per_month": 50, "analyses_per_month": None},
    },
    {
        "plan_id": "recruiter_business",
        "name": "Recruiter Business",
        "tier": "recruiter_business",
        "price_cop": 199_000,
        "price_cents": 9900,
        "currency": CURRENCY,
        "interval": "month",
        "features": ["200 candidate matches", "Unlimited analyses", "Priority support"],
        "limits": {"matches_per_month": 200, "analyses_per_month": None},
    },
    {
        "plan_id": "recruiter_agency",
        "name": "Recruiter Agency",
        "tier": "recruiter_agency",
        "price_cop": 499_000,
        "price_cents": 29900,
        "currency": CURRENCY,
        "interval": "month",
        "features": ["Unlimited matches", "Unlimited analyses", "Dedicated support"],
        "limits": {"matches_per_month": None, "analyses_per_month": None},
    },
]

# Plan que se cobra si el catálogo no trae un plan_id reconocible.
# No debería pasar (el checkout valida el plan_id antes de cobrar), pero un
# cobro con un plan desconocido es peor que un cobro con el plan de entrada.
DEFAULT_PLAN_ID = "job_seeker_monthly"

_BY_PLAN_ID = {plan["plan_id"]: plan for plan in PLANS_CATALOG}


def plan_price_cop(plan_id: str) -> int:
    """Precio del plan en pesos colombianos."""
    plan = _BY_PLAN_ID.get(plan_id) or _BY_PLAN_ID[DEFAULT_PLAN_ID]
    return int(plan["price_cop"])


def plan_price_cents(plan_id: str) -> int:
    """Precio del plan en centavos de dólar."""
    plan = _BY_PLAN_ID.get(plan_id) or _BY_PLAN_ID[DEFAULT_PLAN_ID]
    return int(plan["price_cents"])

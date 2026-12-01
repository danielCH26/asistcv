#!/usr/bin/env python3
"""Verifica que el catálogo que sirve producción sea el del código local.

El fallo que más ha costado en este proyecto no es un bug: es que el
frontend y el backend en producción queden en **commits distintos**. El
frontend nuevo lee `plan.currency`; si el backend todavía sirve el catálogo
viejo, la portada muestra una moneda que no es la que se cobra (o no
muestra nada). El código local tampoco sirve de prueba: dice lo que el
código *dice*, no lo que producción *tiene*.

Este script compara las dos cosas:

  - el catálogo local (`app/services/plans.py`, la fuente de verdad)
  - el catálogo que responde el backend desplegado

Uso:

    uv run python scripts/check_prod_billing.py
    uv run python scripts/check_prod_billing.py --url https://otro-backend

Sale con 0 si producción está alineada, con 1 si no lo está. No cambia
nada: solo reporta.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_URL = "https://asistcv-backend.onrender.com"


def fetch_plans(base_url: str) -> list[dict]:
    """Trae el catálogo del backend desplegado."""
    url = f"{base_url.rstrip('/')}/v1/billing/plans"
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def local_catalogue() -> list[dict]:
    """El catálogo del código que está en este checkout."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.services.plans import PLANS_CATALOG

    return PLANS_CATALOG


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL, help="URL base del backend")
    args = parser.parse_args()

    local = local_catalogue()
    local_by_id = {str(plan["plan_id"]): plan for plan in local}
    local_currency = str(local[0]["currency"]).lower() if local else "?"

    print(f"Backend:             {args.url}")
    print(f"Catálogo local:      {len(local)} planes, moneda {local_currency.upper()}")
    print()

    try:
        remote = fetch_plans(args.url)
    except urllib.error.HTTPError as exc:
        print(f"✗ El backend respondió {exc.code} en /v1/billing/plans")
        return 1
    except urllib.error.URLError as exc:
        print(f"✗ No se pudo hablar con el backend: {exc.reason}")
        return 1

    if not remote:
        print("✗ Producción devolvió un catálogo vacío")
        return 1

    remote_by_id = {str(plan.get("plan_id")): plan for plan in remote}
    remote_currency = str(remote[0].get("currency", "?")).lower()

    print("Plan                Código local   Precio local   Código prod    Precio prod")
    for plan_id, local_plan in local_by_id.items():
        remote_plan = remote_by_id.get(plan_id)
        if remote_plan is None:
            print(f"{plan_id:<20} {'—':<14} {'—':<14} {'NO ESTÁ':<14} —")
            continue
        currency = str(local_plan["currency"]).lower()
        local_price = local_plan.get("price_cop") if currency == "cop" else local_plan.get("price_cents")
        remote_price = remote_plan.get("price_cop") if currency == "cop" else remote_plan.get("price_cents")
        same = "ok" if remote_plan.get("currency") == currency and remote_price == local_price else "DIFIERE"
        print(
            f"{plan_id:<20} {currency.upper():<14} {str(local_price):<14} "
            f"{str(remote_plan.get('currency')).upper():<14} {str(remote_price):<14} {same}"
        )

    print()

    problems: list[str] = []
    if remote_currency != local_currency:
        problems.append(
            f"la moneda del catálogo desplegado es {remote_currency.upper()} "
            f"y la del código local es {local_currency.upper()}"
        )
    missing = set(local_by_id) - set(remote_by_id)
    if missing:
        problems.append(f"faltan planes en producción: {', '.join(sorted(missing))}")

    for plan_id, local_plan in local_by_id.items():
        remote_plan = remote_by_id.get(plan_id)
        if remote_plan is None:
            continue
        currency = str(local_plan["currency"]).lower()
        key = "price_cop" if currency == "cop" else "price_cents"
        if remote_plan.get(key) != local_plan.get(key):
            problems.append(
                f"{plan_id}: precio {remote_plan.get(key)} en producción "
                f"y {local_plan.get(key)} en el código local"
            )

    if problems:
        print("✗ Producción NO está alineada con este checkout:")
        for problem in problems:
            print(f"    - {problem}")
        print()
        print("  Causa más probable: el backend desplegado es de un commit anterior.")
        print("  Render → el servicio → Manual Deploy → Deploy latest commit.")
        print("  (Y desplegar frontend y backend JUNTOS: si no, la portada")
        print("   muestra la moneda del catálogo viejo.)")
        return 1

    print("✓ Producción sirve el mismo catálogo que este checkout "
          f"({local_currency.upper()}, {len(remote)} planes).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

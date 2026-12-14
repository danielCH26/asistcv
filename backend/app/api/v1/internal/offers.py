"""
Internal endpoint that dispatches the offer-search pipeline — issue #55.

Called by the ``offer-sweeper.yml`` GitHub Actions cron job (hourly).
Without it the only triggers were the app wake-up catch-up (which needs
someone to open the app) and the manual ``POST /v1/job-offers/run``
endpoint, so "alertas de ofertas cada N horas" never actually fired on a
schedule.

Auth
----
The endpoint expects ``X-Backend-API-Key: <token>``. We use the same
``backend_api_key`` setting as the rest of the protected endpoints; no
JWT — the cron job can't carry one.

Response
--------
``200`` with the list of users whose search was due. The searches
themselves run in the background (a Tavily + LLM round trip per user
takes longer than the proxy timeout), so the response is a receipt, not
the result. The outcome is in the service logs (``offer_sweep_*``) and
in the ``job_offers`` table.

Wiring
------
Mounted at ``/internal/offers/run`` (no ``/v1`` prefix). The router
prefix in ``app.main`` is ``/internal``.
"""

from __future__ import annotations

import asyncio
import hmac

from fastapi import APIRouter, Header, HTTPException, status

from app.core.config import get_settings
from app.core.logging import get_logger
from app.services.offer_catchup import (
    CATCHUP_TIMEOUT_S,
    build_catchup_search_client,
    dispatch_offer_search,
    find_due_users,
)

logger = get_logger("app.api.internal.offers")

router = APIRouter(tags=["offers-internal"])

API_KEY_HEADER = "X-Backend-API-Key"

# Strong references to the background dispatch tasks: without them the
# event loop may garbage-collect a pending task mid-flight.
_background_tasks: set[asyncio.Task[None]] = set()


def _verify_api_key(provided: str | None) -> bool:
    """Constant-time compare against the configured ``BACKEND_API_KEY``.

    Fails closed: without a configured key nothing is dispatched. The
    sweeper only fires from the GitHub Actions cron, but an open
    endpoint here would let anyone trigger paid searches.
    """
    settings = get_settings()
    expected = settings.backend_api_key
    if not expected:
        logger.warning("internal_offers_no_api_key_configured")
        return False
    if not provided:
        return False
    return hmac.compare_digest(provided, expected)


async def _dispatch_all(settings, user_ids: list[int]) -> None:
    """Run the offer search for every due user, one failure at a time."""
    from app.db.session import get_session_factory

    session_factory = get_session_factory()
    search_client = build_catchup_search_client(settings)

    for user_id in user_ids:
        try:
            outcome = await asyncio.wait_for(
                dispatch_offer_search(
                    user_id,
                    settings,
                    session_factory=session_factory,
                    search_client=search_client,
                ),
                timeout=CATCHUP_TIMEOUT_S,
            )
            logger.info(
                "offer_sweep_dispatched",
                user_id=user_id,
                found=outcome.found,
                new_offers=outcome.new_offers,
            )
        except TimeoutError:
            logger.warning("offer_sweep_timeout", user_id=user_id)
        except Exception as exc:  # noqa: BLE001 — one failed user never blocks the others
            logger.warning(
                "offer_sweep_failed",
                user_id=user_id,
                error=type(exc).__name__,
            )


@router.post("/offers/run")
async def run_offer_searches(
    x_backend_api_key: str | None = Header(default=None, alias=API_KEY_HEADER),
) -> dict[str, object]:
    """Dispatch the offer search for every user whose search is due."""
    if not _verify_api_key(x_backend_api_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="UNAUTHORIZED",
        )

    settings = get_settings()
    if not settings.tavily_api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TAVILY_API_KEY is not configured",
        )

    due = await find_due_users(settings)
    if not due:
        logger.info("offer_sweep_nothing_due")
        return {"status": "nothing_due", "users_due": 0, "user_ids": []}

    task = asyncio.create_task(_dispatch_all(settings, due))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)

    return {"status": "dispatched", "users_due": len(due), "user_ids": due}

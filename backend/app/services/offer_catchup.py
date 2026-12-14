"""Catch-up dispatch of offer-search jobs on app wake — issue #55.

Render free stops the process after ~15 min of inactivity; every wake
boots a NEW process whose lifespan runs this catch-up. Users with offer
preferences whose last run is older than their configured frequency get
their search job dispatched now — the "lazy catch-up" that survives the
sleep, instead of an in-process scheduler that dies with it.

Fire-and-forget by design: the lifespan dispatches via create_task and
never awaits it, so a slow Tavily/DB call never delays startup.

The same dispatch is reachable from ``POST /internal/offers/run`` (the
``offer-sweeper.yml`` cron job), which is what makes "every N hours"
actually happen when nobody opens the app.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import structlog

from app.core.config import Settings
from app.services.offer_prefs import get_offer_prefs, is_stale
from app.services.offer_search_client import TavilyOfferSearchClient
from app.services.offer_search_worker import OfferRunResult, run_offer_search

logger = structlog.get_logger("app.offer_catchup")

# Per-job timeout: a hung Tavily/DB call must not pin the catch-up forever.
CATCHUP_TIMEOUT_S = 120.0


def build_catchup_search_client(settings: Settings) -> TavilyOfferSearchClient | None:
    """Search client for the catch-up, or None when Tavily is unconfigured.

    The absence is a no-op (logged), not an error: the catch-up is a
    background convenience and must never break the startup.
    """
    if not settings.tavily_api_key:
        return None
    return TavilyOfferSearchClient(api_key=settings.tavily_api_key)


def _resolve_session_factory(session_factory):
    if session_factory is None:
        from app.db.session import get_session_factory

        return get_session_factory()
    return session_factory


async def find_due_users(
    settings: Settings,
    *,
    session_factory=None,
    now: datetime | None = None,
) -> list[int]:
    """Read-only scan: the ids of the users whose offer search is DUE.

    "Due" means the last run is missing or older than the user's
    ``frequency_hours`` — exactly the condition ``offer_prefs.is_stale``
    reports (its name is misleading: ``True`` means "a run is due", not
    "the data is stale").
    """
    reference = now or datetime.now(UTC)
    factory = _resolve_session_factory(session_factory)

    from sqlmodel import select

    from app.db.models import User

    due: list[int] = []
    async with factory() as session:
        result = await session.execute(
            select(User).where(User.offer_preferences.is_not(None))
        )
        checked = 0
        for user in result.scalars().all():
            checked += 1
            prefs = get_offer_prefs(user)
            if is_stale(user, prefs, reference):
                due.append(user.id)

    logger.info("offer_catchup_scan", checked=checked, due=len(due))
    return due


async def dispatch_offer_search(
    user_id: int,
    settings: Settings,
    *,
    session_factory=None,
    search_client: TavilyOfferSearchClient | None = None,
) -> OfferRunResult:
    """Run the offer-search pipeline for a single user.

    Raises on failure — the caller decides whether a failed job blocks
    the others (the catch-up) or not (the endpoint).
    """
    factory = _resolve_session_factory(session_factory)
    client = search_client or build_catchup_search_client(settings)
    if client is None:
        raise RuntimeError("tavily_api_key is not configured")

    from app.llm.factory import get_llm_provider

    provider = get_llm_provider()

    return await run_offer_search(
        user_id=user_id,
        session_factory=factory,
        settings=settings,
        search_client=client,
        embedding_provider=provider,
        # Provider compuesto: ademas de los embeddings, refina la query
        # y filtra los resultados que no son vacantes.
        llm_provider=provider,
    )


async def collect_offer_catchup(
    settings: Settings,
    *,
    session_factory=None,
    now: datetime | None = None,
) -> list[tuple[int, OfferRunResult]]:
    """Dispatch every due user's offer search; return ``(user_id, result)``.

    The staleness scan runs first (one read-only session), the jobs are
    dispatched outside it. A failed or timed-out job is logged and
    skipped — the other users' jobs still run.
    """
    search_client = build_catchup_search_client(settings)
    if search_client is None:
        logger.info("offer_catchup_skipped", reason="no_tavily_api_key")
        return []

    factory = _resolve_session_factory(session_factory)
    stale = await find_due_users(settings, session_factory=factory, now=now)

    if not stale:
        logger.info("offer_catchup_nothing_stale")
        return []

    dispatched: list[tuple[int, OfferRunResult]] = []
    for user_id in stale:
        try:
            outcome: OfferRunResult = await asyncio.wait_for(
                dispatch_offer_search(
                    user_id,
                    settings,
                    session_factory=factory,
                    search_client=search_client,
                ),
                timeout=CATCHUP_TIMEOUT_S,
            )
            dispatched.append((user_id, outcome))
            logger.info(
                "offer_catchup_dispatched",
                user_id=user_id,
                found=outcome.found,
                new_offers=outcome.new_offers,
            )
        except TimeoutError:
            logger.warning("offer_catchup_job_timeout", user_id=user_id)
        except Exception as exc:  # noqa: BLE001 — fire-and-forget: one failed job never blocks the others
            logger.warning(
                "offer_catchup_job_failed",
                user_id=user_id,
                error=type(exc).__name__,
            )
    return dispatched


async def run_offer_catchup(
    settings: Settings,
    *,
    session_factory=None,
    now: datetime | None = None,
) -> list[int]:
    """Dispatch stale users' offer-search jobs; return the dispatched ids."""
    results = await collect_offer_catchup(
        settings, session_factory=session_factory, now=now
    )
    return [user_id for user_id, _ in results]

"""
Tests for the internal offer-sweep endpoint (``POST /internal/offers/run``).

Issue #55: without a periodic trigger the offer pipeline only ran when
somebody opened the app (wake-up catch-up) or hit the manual endpoint, so
"alerts every N hours" never fired on a schedule. The endpoint is what
the ``offer-sweeper.yml`` cron job calls.

The endpoint is API-key protected (no JWT — the cron can't carry one) and
must fail closed: an open endpoint here would let anyone trigger paid
Tavily searches.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.v1.internal import offers as offers_internal
from app.services.offer_search_worker import OfferRunResult

API_KEY = "test-sweep-key"
HEADER = "X-Backend-API-Key"


@pytest.fixture
def sweep_env(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Settings with the API key and a Tavily key configured."""
    from app.core.config import get_settings

    monkeypatch.setenv("BACKEND_API_KEY", API_KEY)
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


@pytest.fixture
def client() -> TestClient:
    from app.main import app

    return TestClient(app)


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


def test_requires_api_key(client: TestClient) -> None:
    """No key -> 401 (the cron job can't carry a JWT)."""
    response = client.post("/internal/offers/run")
    assert response.status_code == 401


def test_rejects_wrong_api_key(client: TestClient, sweep_env: Any) -> None:
    response = client.post("/internal/offers/run", headers={HEADER: "wrong-key"})
    assert response.status_code == 401


def test_fails_closed_without_configured_key(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No BACKEND_API_KEY configured -> the endpoint refuses to dispatch."""
    from app.core.config import get_settings

    monkeypatch.setenv("BACKEND_API_KEY", "")
    get_settings.cache_clear()
    try:
        response = client.post("/internal/offers/run", headers={HEADER: "anything"})
        assert response.status_code == 401
    finally:
        get_settings.cache_clear()


def test_returns_503_without_tavily(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without Tavily there is nothing to search with: 503, not a fake 200."""
    from app.core.config import get_settings

    monkeypatch.setenv("BACKEND_API_KEY", API_KEY)
    monkeypatch.setenv("TAVILY_API_KEY", "")
    get_settings.cache_clear()
    try:
        response = client.post("/internal/offers/run", headers={HEADER: API_KEY})
        assert response.status_code == 503
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


def test_reports_nothing_due(
    client: TestClient, sweep_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No user due -> the sweep reports it instead of pretending to run."""
    monkeypatch.setattr(
        offers_internal, "find_due_users", _stub_due_users([])
    )
    response = client.post("/internal/offers/run", headers={HEADER: API_KEY})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "nothing_due"
    assert body["users_due"] == 0
    assert body["user_ids"] == []


def test_reports_users_due(
    client: TestClient, sweep_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The receipt lists the users whose search was dispatched."""
    monkeypatch.setattr(
        offers_internal, "find_due_users", _stub_due_users([7, 9])
    )
    monkeypatch.setattr(
        offers_internal, "_dispatch_all", _stub_dispatch()
    )
    response = client.post("/internal/offers/run", headers={HEADER: API_KEY})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "dispatched"
    assert body["users_due"] == 2
    assert body["user_ids"] == [7, 9]


async def test_dispatch_all_runs_every_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every due user is searched; one failure doesn't block the others."""
    calls: list[int] = []

    async def fake_dispatch(user_id: int, *args: Any, **kwargs: Any) -> OfferRunResult:
        calls.append(user_id)
        if user_id == 1:
            raise RuntimeError("boom")
        return OfferRunResult(found=3, new_offers=2)

    monkeypatch.setattr(offers_internal, "dispatch_offer_search", fake_dispatch)
    monkeypatch.setattr(offers_internal, "build_catchup_search_client", lambda *_a, **_k: object())

    from app.core.config import get_settings

    await offers_internal._dispatch_all(get_settings(), [1, 2])

    assert calls == [1, 2]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _stub_due_users(user_ids: list[int]):
    async def fake_find_due_users(*_args: Any, **_kwargs: Any) -> list[int]:
        return user_ids

    return fake_find_due_users


def _stub_dispatch():
    async def fake_dispatch_all(*_args: Any, **_kwargs: Any) -> None:
        return None

    return fake_dispatch_all

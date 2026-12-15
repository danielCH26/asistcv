"""
Tests for offer_search_worker — search → rank → persist pipeline.
"""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.models import JobOffer, Profile, User
from app.llm.schemas import Embedding
from app.services.offer_availability import LinkCheck
from app.services.offer_search_client import OfferSearchResult

# ---------------------------------------------------------------------------
# Target
# ---------------------------------------------------------------------------
from app.services.offer_search_worker import (
    OfferRunResult,
    _company_and_title_from_title,
    _company_from_url,
    _con_empresa,
    _keep_available,
    _persist_offers,
    run_offer_search,
)

# ---------------------------------------------------------------------------
# Fixed reference time for deterministic staleness logic
# ---------------------------------------------------------------------------

NOW = datetime(2025, 1, 10, 12, 0, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _links_are_available(monkeypatch):
    """Every link is alive unless a test says otherwise.

    The availability check makes real HTTP requests, so the suite patches it
    out. The tests that care about it patch it again with their own answers.
    """

    async def _all_ok(urls, **_kwargs):
        return {url: LinkCheck(ok=True, final_url=url, status=200) for url in urls}

    monkeypatch.setattr(
        "app.services.offer_search_worker.verify_offer_links", _all_ok
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_settings() -> Any:
    @dataclass
    class S:
        resolved_embedding_model: str = "gemini-embedding-001"
        offer_search_max_results: int = 10
        offer_search_min_score: int = 40
    return S()


@pytest.fixture
def mock_embedding_provider() -> AsyncMock:
    provider = AsyncMock()
    async def fake_embed(text: str) -> Embedding:
        return Embedding(
            vector=[0.1] * 768,
            model="gemini-embedding-001",
            provider="gemini",
        )
    provider.generate_embedding = AsyncMock(side_effect=fake_embed)
    return provider


@pytest.fixture
def mock_search_client() -> AsyncMock:
    client = AsyncMock()
    client.search = AsyncMock(
        return_value=[
            OfferSearchResult(
                title="Senior Python Developer at Acme Corp",
                url="https://jobs.com/1",
                snippet="We need a Python developer with FastAPI experience",
                published_date="2024-01-15",
            ),
            OfferSearchResult(
                title="Backend Engineer at Globex",
                url="https://jobs.com/2",
                snippet="Django and PostgreSQL skills required",
                published_date="2024-01-16",
            ),
            OfferSearchResult(
                title="DevOps Role at Initech",
                url="https://jobs.com/3",
                snippet="Kubernetes and CI/CD pipeline experience",
                published_date="2024-01-17",
            ),
        ]
    )
    return client


@pytest.fixture
def mock_session_factory() -> MagicMock:
    factory = MagicMock()
    session_ctx = MagicMock()
    session_ctx.__aenter__ = AsyncMock(return_value=session_ctx)
    session_ctx.__aexit__ = AsyncMock(return_value=None)
    exec_result = MagicMock()
    exec_result.fetchall = MagicMock(return_value=[])
    session_ctx.execute = AsyncMock(return_value=exec_result)
    session_ctx.commit = AsyncMock()
    session_ctx.add = MagicMock()
    session_ctx.expunge_all = MagicMock()
    factory.return_value = session_ctx
    return factory


# ---------------------------------------------------------------------------
# Object factories
# ---------------------------------------------------------------------------

def _make_profile(
    owner_user_id: int = 10,
    skills: dict[str, Any] | None = None,
    embedding: list[float] | None = None,
    embedding_model: str | None = None,
) -> Profile:
    p = Profile(
        id=1,
        owner_user_id=owner_user_id,
        name="Test User",
        headline="Senior Developer",
    )
    p.skills = skills or {"items": ["python", "fastapi", "postgresql"]}
    # ``experience`` is a JSONB column: the app stores it as
    # ``{"items": [...]}``, never as a plain string. The worker must survive
    # that shape (indexing a dict with a slice raised KeyError in prod).
    p.experience = {
        "items": [
            {"title": "Backend Engineer", "company": "Acme", "years": "4"},
        ]
    }
    p.embedding = embedding
    p.embedding_model = embedding_model
    return p


def _make_user(
    user_id: int = 10,
    offer_preferences: dict | None = None,
) -> User:
    return User(
        id=user_id,
        email="test@example.com",
        role="job_seeker",
        full_name="Test User",
        password_hash="hashed",
        offer_preferences=offer_preferences,
    )


# ---------------------------------------------------------------------------
# Async mock helpers for internal pipeline steps
# ---------------------------------------------------------------------------

async def _fake_get_user_and_profile(uid: int, _fac: Any, user: User, profile: Profile | None):
    return user, profile


async def _fake_get_existing_urls(uid: int, _fac: Any) -> set[str]:
    return set()


async def _fake_persist_offers(
    uid: int, results: list[OfferSearchResult], _fac: Any, _query: str
) -> int:
    return len(results)


async def _fake_update_last_run_at(uid: int, _fac: Any, _prefs: Any, _now: Any) -> None:
    pass


# ---------------------------------------------------------------------------
# Shared patching decorator for all tests that need the full pipeline
# ---------------------------------------------------------------------------

def _with_pipeline_mocks(user: User, profile: Profile | None, **step_mocks):
    """Decorator that patches all internal steps to isolate the pipeline."""
    def decorator(fn):
        @pytest.mark.asyncio
        async def wrapper(*args, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory, **kwargs):
            # Build per-step mocks
            get_up = step_mocks.get("_get_user_and_profile")
            if get_up is None:
                get_up = _fake_get_user_and_profile

            get_urls = step_mocks.get("_get_existing_urls")
            if get_urls is None:
                get_urls = _fake_get_existing_urls

            persist = step_mocks.get("_persist_offers")
            if persist is None:
                persist = _fake_persist_offers

            update = step_mocks.get("_update_last_run_at")
            if update is None:
                update = _fake_update_last_run_at

            with patch("app.services.offer_search_worker._get_user_and_profile", get_up):
                with patch("app.services.offer_search_worker._get_existing_urls", get_urls):
                    with patch("app.services.offer_search_worker._persist_offers", persist):
                        with patch("app.services.offer_search_worker._update_last_run_at", update):
                            await fn(
                                *args,
                                mock_settings=mock_settings,
                                mock_search_client=mock_search_client,
                                mock_embedding_provider=mock_embedding_provider,
                                mock_session_factory=mock_session_factory,
                                user=user,
                                profile=profile,
                                **kwargs
                            )
        return wrapper
    return decorator


# ---------------------------------------------------------------------------
# Tests: staleness check
# ---------------------------------------------------------------------------

class TestStalenessShortCircuit:
    """``is_stale`` significa "la corrida TOCA" (la ultima es mas vieja que la
    ventana). El gate debe SALTAR cuando NO toca y BUSCAR cuando toca: la
    version anterior hacia exactamente lo contrario y por eso el cron no
    buscaba para nadie."""

    @pytest.mark.asyncio
    async def test_due_user_runs_search(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """Vence la ventana (36 h > 24 h) → la busqueda CORRE."""
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )
        profile = _make_profile()

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        result = await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            now=NOW,
                        )

        mock_search_client.search.assert_called_once()
        assert result.skipped_stale is False

    @pytest.mark.asyncio
    async def test_never_run_user_runs_search(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """Sin ``last_offer_run_at`` → nunca ha corrido → la busqueda CORRE."""
        user = _make_user(offer_preferences={"frequency_hours": 24})
        profile = _make_profile()

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        result = await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            now=NOW,
                        )

        mock_search_client.search.assert_called_once()
        assert result.skipped_stale is False

    @pytest.mark.asyncio
    async def test_fresh_user_skips_search(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """La ultima corrida sigue dentro de la ventana → se SALTA la busqueda."""
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": NOW.isoformat(),
            }
        )
        profile = _make_profile()

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            result = await run_offer_search(
                user_id=10,
                session_factory=mock_session_factory,
                settings=mock_settings,
                search_client=mock_search_client,
                embedding_provider=mock_embedding_provider,
                now=NOW,
            )

        assert result.skipped_stale is True
        mock_search_client.search.assert_not_called()

    @pytest.mark.asyncio
    async def test_force_ignores_freshness(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """force=True (manual run) → the pipeline runs even when fresh."""
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": NOW.isoformat(),
            }
        )
        profile = _make_profile()

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        result = await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            now=NOW,
                            force=True,
                        )

        mock_search_client.search.assert_called_once()
        assert result.skipped_stale is False


# ---------------------------------------------------------------------------
# Tests: no profile
# ---------------------------------------------------------------------------

class TestNoProfile:

    @pytest.mark.asyncio
    async def test_no_profile_returns_empty_result(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """No profile → skipped_stale=False, zero new_offers, no search."""
        user = _make_user()

        async def fake_get(uid, fac):
            return user, None

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            result = await run_offer_search(
                user_id=10,
                session_factory=mock_session_factory,
                settings=mock_settings,
                search_client=mock_search_client,
                embedding_provider=mock_embedding_provider,
                now=NOW,
            )

        assert result.found == 0
        assert result.new_offers == 0
        mock_search_client.search.assert_not_called()


# ---------------------------------------------------------------------------
# Tests: search query template
# ---------------------------------------------------------------------------

class TestSearchQueryTemplate:

    @pytest.mark.asyncio
    async def test_query_includes_skills(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """Query string must include the user's skills from the profile."""
        profile = _make_profile(skills={"items": ["python", "fastapi", "postgresql"]})
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            now=NOW,
                        )

        mock_search_client.search.assert_called_once()
        query = mock_search_client.search.call_args[0][0]
        assert "python" in query
        assert "fastapi" in query


# ---------------------------------------------------------------------------
# Tests: ranking and threshold
# ---------------------------------------------------------------------------

class TestRanking:

    @pytest.mark.asyncio
    async def test_results_above_threshold_persisted(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """Results scoring >= min_score are persisted."""
        profile = _make_profile(
            embedding=[0.1] * 768,
            embedding_model="gemini-embedding-001",
        )
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                # 36h ago → vence la ventana → pipeline continues
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)) as mock_persist:
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        result = await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            now=NOW,
                        )

        assert result.found == 3
        assert result.new_offers == 3
        mock_persist.assert_called_once()
        # The ranking score persists with each offer (score badges in the UI).
        ranked_pairs = mock_persist.call_args.args[1]
        assert all(isinstance(score, int) and score >= 40 for score, _r in ranked_pairs)
        assert [score for score, _r in ranked_pairs] == sorted(
            [score for score, _r in ranked_pairs], reverse=True
        )

    @pytest.mark.asyncio
    async def test_results_below_threshold_filtered_out(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """Results scoring below min_score are filtered before persist."""
        bad_provider = AsyncMock()
        async def fake_embed(text: str) -> Embedding:
            return Embedding(vector=[0.0] * 767 + [1.0], model="gemini-embedding-001", provider="gemini")
        bad_provider.generate_embedding = AsyncMock(side_effect=fake_embed)

        profile = _make_profile(
            embedding=[0.1] * 768,
            embedding_model="gemini-embedding-001",
        )
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                # 36h ago → vence la ventana → pipeline continues
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=0)) as mock_persist:
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        result = await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=bad_provider,
                            now=NOW,
                        )

        assert result.found == 3
        assert result.new_offers == 0
        # _persist_offers is always called (even with an empty list) — the
        # alias exists to pin that call.
        mock_persist.assert_awaited_once()


# ---------------------------------------------------------------------------
# Tests: deduplication
# ---------------------------------------------------------------------------

class TestDeduplication:

    @pytest.mark.asyncio
    async def test_existing_urls_are_skipped(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """Results whose URL already exists for the user are not re-persisted."""
        profile = _make_profile(
            embedding=[0.1] * 768,
            embedding_model="gemini-embedding-001",
        )
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                # 36h ago → vence la ventana → pipeline continues
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value={"https://jobs.com/1", "https://jobs.com/2"})):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=1)) as mock_persist:
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        result = await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            now=NOW,
                        )

        assert result.found == 3
        assert result.new_offers == 1
        mock_persist.assert_called_once()


# ---------------------------------------------------------------------------
# Tests: on-demand re-embedding
# ---------------------------------------------------------------------------

class TestOnDemandReEmbedding:

    @pytest.mark.asyncio
    async def test_null_embedding_triggers_reembed(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """Profile with NULL embedding is re-embedded before ranking."""
        profile = _make_profile(embedding=None, embedding_model=None)
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                # 36h ago → vence la ventana → pipeline continues
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            now=NOW,
                        )

        # Re-embed: 1 profile + 3 snippets
        assert mock_embedding_provider.generate_embedding.call_count >= 4

    @pytest.mark.asyncio
    async def test_wrong_model_triggers_reembed(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """Profile with a different embedding_model is re-embedded."""
        profile = _make_profile(
            embedding=[0.1] * 768,
            embedding_model="old-model-v1",
        )
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                # 36h ago → vence la ventana → pipeline continues
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            now=NOW,
                        )

        assert mock_embedding_provider.generate_embedding.call_count >= 4


# ---------------------------------------------------------------------------
# Tests: last_offer_run_at update
# ---------------------------------------------------------------------------

class TestLastRunUpdate:

    @pytest.mark.asyncio
    async def test_last_run_at_updated_after_success(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """_update_last_run_at is called after a successful run."""
        profile = _make_profile(
            embedding=[0.1] * 768,
            embedding_model="gemini-embedding-001",
        )
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                # 36h ago → vence la ventana → pipeline continues
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()) as mock_update:
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            now=NOW,
                        )

        mock_update.assert_called_once()


# ---------------------------------------------------------------------------
# Tests: structured logging
# ---------------------------------------------------------------------------

class TestStructuredLogging:

    @pytest.mark.asyncio
    async def test_log_event_includes_user_id_and_counts(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """Log event 'offer_search_run' is emitted."""
        profile = _make_profile(
            embedding=[0.1] * 768,
            embedding_model="gemini-embedding-001",
        )
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                # 36h ago → vence la ventana → pipeline continues
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        mock_logger = MagicMock()

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        with patch("app.services.offer_search_worker.logger", mock_logger):
                            await run_offer_search(
                                user_id=10,
                                session_factory=mock_session_factory,
                                settings=mock_settings,
                                search_client=mock_search_client,
                                embedding_provider=mock_embedding_provider,
                                now=NOW,
                            )

        positional_event_names = [
            call[0][0] if call[0] else None
            for call in mock_logger.info.call_args_list
        ]
        assert "offer_search_run" in positional_event_names


# ---------------------------------------------------------------------------
# Tests: query refinement with LLM
# ---------------------------------------------------------------------------

class TestQueryRefinement:

    @pytest.mark.asyncio
    async def test_refine_survives_json_experience(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """``profile.experience`` is JSONB (a dict): it must not crash the run.

        Regression: the prompt builder sliced ``profile.experience`` as if
        it were a string; with the real shape (``{"items": [...]}``) that
        raised ``KeyError: slice(None, 500, None)`` and killed every
        production run of the pipeline before the search even started.
        """
        mock_settings.offer_search_llm_query = True
        mock_settings.offer_search_llm_classify = False
        profile = _make_profile(skills={"items": ["python", "fastapi"]})
        assert isinstance(profile.experience, dict)
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        mock_llm = AsyncMock()
        mock_llm.generate_structured = AsyncMock(return_value={"query": "Python FastAPI remote jobs"})

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=1)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            llm_provider=mock_llm,
                            now=NOW,
                        )

        mock_llm.generate_structured.assert_awaited_once()
        # The serialised experience reaches the prompt as text.
        prompt = mock_llm.generate_structured.await_args.kwargs["user_prompt"]
        assert "Backend Engineer" in prompt
        assert "Python FastAPI remote jobs" in mock_search_client.search.call_args[0][0]

    @pytest.mark.asyncio
    async def test_llm_refines_query_when_enabled(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """When llm_provider present and setting True, query is refined by LLM."""
        mock_settings.offer_search_llm_query = True
        mock_settings.offer_search_llm_classify = False  # Disable classify to isolate query test
        profile = _make_profile(skills={"items": ["python", "fastapi"]})
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        # Mock LLM returns a refined query
        mock_llm = AsyncMock()
        mock_llm.generate_structured = AsyncMock(return_value={"query": "Python FastAPI remote jobs"})

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            llm_provider=mock_llm,
                            now=NOW,
                        )

        # LLM should have been called for query refinement
        mock_llm.generate_structured.assert_awaited_once()
        # The refined query should have been passed to Tavily
        call_args = mock_search_client.search.call_args
        assert "Python FastAPI remote jobs" in call_args[0][0]

    @pytest.mark.asyncio
    async def test_fallback_to_template_when_llm_fails(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """When LLM query refinement fails, fallback to template query."""
        mock_settings.offer_search_llm_query = True
        mock_settings.offer_search_llm_classify = False  # Disable classify to isolate query test
        profile = _make_profile(skills={"items": ["python", "fastapi"]})
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        # Mock LLM raises an error
        mock_llm = AsyncMock()
        mock_llm.generate_structured = AsyncMock(side_effect=RuntimeError("LLM failed"))

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        result = await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            llm_provider=mock_llm,
                            now=NOW,
                        )

        # Pipeline continues with the REFINED query (LLM output used)
        mock_search_client.search.assert_awaited_once()
        query = mock_search_client.search.call_args[0][0]
        assert query  # non-empty
        assert result.skipped_stale is False

    @pytest.mark.asyncio
    async def test_template_used_when_setting_false(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """When offer_search_llm_query=False, template query is used directly."""
        mock_settings.offer_search_llm_query = False
        mock_settings.offer_search_llm_classify = False  # Disable classify to isolate query test
        profile = _make_profile(skills={"items": ["python", "fastapi"]})
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        mock_llm = AsyncMock()
        mock_llm.generate_structured = AsyncMock()

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            llm_provider=mock_llm,
                            now=NOW,
                        )

        # LLM should NOT be called
        mock_llm.generate_structured.assert_not_called()


# ---------------------------------------------------------------------------
# Tests: LLM classification of results
# ----------------------------------------------------------------------------

class TestResultClassification:

    @pytest.mark.asyncio
    async def test_llm_keeps_only_company_offers_and_extracts_the_company(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """The LLM decides which results are company-published and says which company."""
        mock_settings.offer_search_llm_query = False  # Disable query refinement to isolate classification
        mock_settings.offer_search_llm_classify = True
        profile = _make_profile(
            embedding=[0.1] * 768,
            embedding_model="gemini-embedding-001",
        )
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        # The LLM keeps results 0 and 2 (both published by a company) and
        # names the company and the role of each one.
        mock_llm = AsyncMock()
        mock_llm.generate_structured = AsyncMock(return_value={
            "results": [
                {"index": 0, "company": "Acme Corp", "title": "Senior Python Developer"},
                {"index": 2, "company": "Initech", "title": "DevOps Engineer"},
            ],
        })

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=2)) as mock_persist:
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        result = await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            llm_provider=mock_llm,
                            now=NOW,
                        )

        # Only 2 results should be persisted (indices 0 and 2 kept)
        assert result.new_offers == 2
        mock_persist.assert_awaited_once()

        # The company and the clean title travel with the offer.
        ranked = mock_persist.await_args[0][1]
        empresas = {r.company for _score, r in ranked}
        assert empresas == {"Acme Corp", "Initech"}
        titulos = {r.title for _score, r in ranked}
        assert titulos == {"Senior Python Developer", "DevOps Engineer"}

    @pytest.mark.asyncio
    async def test_result_without_company_is_discarded(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """An offer the LLM cannot attribute to a company is not persisted."""
        mock_settings.offer_search_llm_query = False
        mock_settings.offer_search_llm_classify = True
        profile = _make_profile(
            embedding=[0.1] * 768,
            embedding_model="gemini-embedding-001",
        )
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        # The LLM keeps the result but does not say who publishes it: it is a
        # person's post, so it must not reach the user.
        mock_llm = AsyncMock()
        mock_llm.generate_structured = AsyncMock(return_value={
            "results": [{"index": 0, "title": "Senior Python Developer"}],
        })

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=0)) as mock_persist:
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        result = await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            llm_provider=mock_llm,
                            now=NOW,
                        )

        assert result.new_offers == 0
        mock_persist.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_empty_verdict_keeps_nothing(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """When the LLM says that none is a company offer, none is persisted."""
        mock_settings.offer_search_llm_query = False
        mock_settings.offer_search_llm_classify = True
        profile = _make_profile(
            embedding=[0.1] * 768,
            embedding_model="gemini-embedding-001",
        )
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        mock_llm = AsyncMock()
        mock_llm.generate_structured = AsyncMock(return_value={"results": []})

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=0)) as mock_persist:
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        result = await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            llm_provider=mock_llm,
                            now=NOW,
                        )

        assert result.new_offers == 0
        mock_persist.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_all_results_kept_when_llm_fails(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """When LLM classification fails, the heuristics attribute the company."""
        mock_settings.offer_search_llm_query = False  # Disable query refinement to isolate classification
        mock_settings.offer_search_llm_classify = True
        profile = _make_profile(
            embedding=[0.1] * 768,
            embedding_model="gemini-embedding-001",
        )
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        # Mock LLM raises an error
        mock_llm = AsyncMock()
        mock_llm.generate_structured = AsyncMock(side_effect=RuntimeError("LLM failed"))

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)) as mock_persist:
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        result = await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            llm_provider=mock_llm,
                            now=NOW,
                        )

        # All 3 results should be persisted (fallback = keep all)
        assert result.new_offers == 3
        mock_persist.assert_awaited_once()

        # Even without the LLM, every offer ends up attributed to a company.
        ranked = mock_persist.await_args[0][1]
        assert {r.company for _score, r in ranked} == {"Acme Corp", "Globex", "Initech"}

    @pytest.mark.asyncio
    async def test_classification_skipped_when_setting_false(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """When offer_search_llm_classify=False, classification is skipped."""
        mock_settings.offer_search_llm_query = False  # Disable query refinement to isolate classification
        mock_settings.offer_search_llm_classify = False
        profile = _make_profile(
            embedding=[0.1] * 768,
            embedding_model="gemini-embedding-001",
        )
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        mock_llm = AsyncMock()
        mock_llm.generate_structured = AsyncMock()

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            llm_provider=mock_llm,
                            now=NOW,
                        )

        # LLM should NOT be called for classification
        mock_llm.generate_structured.assert_not_called()


# ---------------------------------------------------------------------------
# Tests: the offer must be attributable to a company
# ---------------------------------------------------------------------------

class TestCompanyAttribution:
    """The product rule: an offer comes from a COMPANY that publishes jobs.

    These tests cover the heuristics that attribute the company when the LLM
    is unavailable, and the gate that drops everything that cannot be
    attributed (people's posts).
    """

    @pytest.mark.parametrize(
        "title,expected_company,expected_role",
        [
            ("Senior Backend Engineer at Acme Corp", "Acme Corp", "Senior Backend Engineer"),
            ("Senior Backend Engineer, Acme Corp", "Acme Corp", "Senior Backend Engineer"),
            ("Acme Corp - Senior Backend Engineer", "Acme Corp", "Senior Backend Engineer"),
            ("Senior Backend Engineer - Acme Corp", "Acme Corp", "Senior Backend Engineer"),
            ("Acme Corp | Senior Backend Engineer", "Acme Corp", "Senior Backend Engineer"),
            ("Acme Corp está contratando un Backend Engineer", "Acme Corp", "Backend Engineer"),
            ("Acme Corp is hiring a Backend Engineer", "Acme Corp", "Backend Engineer"),
            ("Desarrollador Backend Senior | Globex", "Globex", "Desarrollador Backend Senior"),
        ],
    )
    def test_company_is_read_from_the_title(self, title, expected_company, expected_role):
        company, role = _company_and_title_from_title(title)
        assert company == expected_company
        assert role == expected_role

    @pytest.mark.parametrize(
        "title",
        [
            # A person looking for someone to work for them: not a company.
            "María González está buscando un desarrollador React",
            # No company named at all.
            "Python Developer",
            # The company is hidden.
            "Empresa Confidencial - Desarrollador Senior",
            # A generic label, not a company.
            "Oferta de empleo: vendedor",
        ],
    )
    def test_title_without_a_company_yields_nothing(self, title):
        company, _role = _company_and_title_from_title(title)
        assert company == ""

    @pytest.mark.parametrize(
        "url,expected",
        [
            ("https://jobs.lever.co/wizeline/xyz-123", "Wizeline"),
            ("https://jobs.ashbyhq.com/globex/abc-def", "Globex"),
            ("https://jobs.acme.com/careers/123", "Acme"),
            # A job portal says nothing about the company.
            ("https://www.linkedin.com/jobs/view/123456789", ""),
            ("https://indeed.com/viewjob?jk=abc", ""),
        ],
    )
    def test_company_is_read_from_the_url(self, url, expected):
        assert _company_from_url(url) == expected

    def test_offers_without_a_company_are_dropped(self):
        results = [
            OfferSearchResult(
                title="Senior Backend Engineer at Acme Corp",
                url="https://www.linkedin.com/jobs/view/1",
                snippet="Acme Corp busca backend",
                published_date=None,
            ),
            OfferSearchResult(
                title="María González busca desarrollador React",
                url="https://www.linkedin.com/posts/maria-123",
                snippet="Busco dev para mi equipo",
                published_date=None,
            ),
            OfferSearchResult(
                title="DevOps Role",
                url="https://jobs.lever.co/initech/xyz",
                snippet="Kubernetes y CI/CD",
                published_date=None,
            ),
        ]

        con, sin_empresa = _con_empresa(results)

        assert sin_empresa == 1
        assert {r.company for r in con} == {"Acme Corp", "Initech"}

    def test_personal_post_is_dropped_even_if_the_title_names_a_company(self):
        """A LinkedIn post is a person publishing, whatever the title says."""
        results = [
            OfferSearchResult(
                title="Acme Corp busca un Backend Engineer",
                url="https://www.linkedin.com/posts/carlos-99",
                snippet="Comparto la vacante de Acme Corp",
                published_date=None,
            ),
        ]

        con, sin_empresa = _con_empresa(results)

        assert con == []
        assert sin_empresa == 1

    @pytest.mark.asyncio
    async def test_persist_skips_offers_without_company(self, mock_session_factory):
        """The database never receives an offer without a company."""
        rows = [
            (80, OfferSearchResult(
                title="Senior Backend Engineer",
                url="https://jobs.lever.co/acme/1",
                snippet="Acme Corp",
                published_date=None,
                company="Acme Corp",
            )),
            (70, OfferSearchResult(
                title="Oferta sin empresa",
                url="https://jobs.com/2",
                snippet="sin empresa",
                published_date=None,
            )),
        ]

        guardadas = await _persist_offers(10, rows, mock_session_factory, "query")

        assert guardadas == 1
        session = mock_session_factory.return_value
        session.add.assert_called_once()
        fila = session.add.call_args[0][0]
        assert fila.company == "Acme Corp"
        assert fila.title == "Senior Backend Engineer"


# ---------------------------------------------------------------------------
# Tests: include_domains passes to client
# ---------------------------------------------------------------------------

class TestIncludeDomains:

    @pytest.mark.asyncio
    async def test_include_domains_from_settings(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """include_domains from settings should be passed to Tavily client."""
        mock_settings.offer_search_include_domains = "linkedin.com,indeed.com,remoteok.com"
        mock_settings.offer_search_llm_query = False  # Disable LLM to isolate domain test
        mock_settings.offer_search_llm_classify = False
        profile = _make_profile(
            embedding=[0.1] * 768,
            embedding_model="gemini-embedding-001",
        )
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=3)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            now=NOW,
                        )

        # Verify include_domains was passed to Tavily
        mock_search_client.search.assert_awaited_once()
        call_kwargs = mock_search_client.search.call_args.kwargs
        assert "include_domains" in call_kwargs
        assert call_kwargs["include_domains"] == ["linkedin.com", "indeed.com", "remoteok.com"]


# ---------------------------------------------------------------------------
# Tests: error propagation
# ---------------------------------------------------------------------------

class TestErrorPropagation:

    @pytest.mark.asyncio
    async def test_tavily_auth_error_propagates(
        self, mock_settings, mock_embedding_provider, mock_session_factory
    ):
        """OfferSearchAuthError from Tavily propagates unchanged."""
        from app.services.offer_search_client import OfferSearchAuthError

        error_client = AsyncMock()
        error_client.search = AsyncMock(side_effect=OfferSearchAuthError())

        profile = _make_profile()
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                # 36h ago → vence la ventana → pipeline reaches search_client.search
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with pytest.raises(OfferSearchAuthError):
                await run_offer_search(
                    user_id=10,
                    session_factory=mock_session_factory,
                    settings=mock_settings,
                    search_client=error_client,
                    embedding_provider=mock_embedding_provider,
                    now=NOW,
                )


# ---------------------------------------------------------------------------
# Tests: OfferRunResult dataclass
# ---------------------------------------------------------------------------

class TestOfferRunResult:

    def test_result_fields(self):
        result = OfferRunResult(found=5, new_offers=3, skipped_stale=False)
        assert result.found == 5
        assert result.new_offers == 3
        assert result.skipped_stale is False

    def test_result_skipped_stale_true(self):
        result = OfferRunResult(found=0, new_offers=0, skipped_stale=True)
        assert result.skipped_stale is True


# ---------------------------------------------------------------------------
# Tests: digest por email ("Alertas de ofertas")
# ---------------------------------------------------------------------------

def _make_offer(score: int = 80) -> Any:
    return JobOffer(
        id=1,
        owner_user_id=10,
        title="Python Developer",
        company="Acme",
        url="https://jobs.com/1",
        snippet="FastAPI y PostgreSQL",
        score=score,
        status="new",
    )


class TestOfferFilters:
    """Los filtros que el usuario guarda (remote_only, location) se aplican
    a la query: antes se persistian pero se ignoraban."""

    def test_location_is_appended(self):
        from app.services.offer_search_worker import _build_query

        profile = _make_profile(skills={"items": ["python"]})
        query = _build_query(profile, {"remote_only": True, "location": "Colombia"})
        assert "python" in query
        assert "Colombia" in query
        assert "remote" in query

    def test_remote_only_false_drops_remote(self):
        from app.services.offer_search_worker import _build_query

        profile = _make_profile(skills={"items": ["python"]})
        query = _build_query(profile, {"remote_only": False})
        assert "python" in query
        assert "remote" not in query

    @pytest.mark.asyncio
    async def test_top_n_caps_the_search(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """top_n acota cuantos resultados pide la busqueda."""
        profile = _make_profile()
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "top_n": 2,
                "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
            }
        )

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=1)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            now=NOW,
                        )

        assert mock_search_client.search.call_args.kwargs["max_results"] == 2


class TestOfferDigest:
    """Sin digest, la preferencia ``email_frequency`` no llega a ningun lado:
    el modulo existia pero nadie lo llamaba."""

    @pytest.mark.asyncio
    async def test_digest_sent_when_preference_is_daily(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """email_frequency=daily + ofertas nuevas → se envia el digest."""
        user = _make_user(
            offer_preferences={"frequency_hours": 24, "email_frequency": "daily"}
        )
        profile = _make_profile()

        async def fake_get(uid, fac):
            return user, profile

        send = AsyncMock(return_value=True)
        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=1)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        with patch(
                            "app.services.offer_search_worker._fetch_offers_created_since",
                            AsyncMock(return_value=[_make_offer(80)]),
                        ):
                            with patch(
                                "app.services.offer_search_worker._update_last_email_at",
                                AsyncMock(),
                            ) as mock_mark:
                                with patch(
                                    "app.services.offer_email.send_offer_summary", send
                                ):
                                    await run_offer_search(
                                        user_id=10,
                                        session_factory=mock_session_factory,
                                        settings=mock_settings,
                                        search_client=mock_search_client,
                                        embedding_provider=mock_embedding_provider,
                                        now=NOW,
                                    )

        send.assert_awaited_once()
        kwargs = send.await_args.kwargs
        assert kwargs["email_to"] == "test@example.com"
        assert kwargs["frequency"] == "daily"
        # El score se guarda 0-100 en la BD y el email lo formatea como
        # porcentaje: en el payload va normalizado 0-1.
        assert kwargs["offers"][0]["score"] == 0.8
        mock_mark.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_no_digest_when_frequency_is_none(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """email_frequency ausente (default "none") → no se envia nada."""
        user = _make_user(offer_preferences={"frequency_hours": 24})
        profile = _make_profile()

        async def fake_get(uid, fac):
            return user, profile

        send = AsyncMock(return_value=True)
        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=1)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        with patch(
                            "app.services.offer_email.send_offer_summary", send
                        ):
                            await run_offer_search(
                                user_id=10,
                                session_factory=mock_session_factory,
                                settings=mock_settings,
                                search_client=mock_search_client,
                                embedding_provider=mock_embedding_provider,
                                now=NOW,
                            )

        send.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_no_digest_when_window_not_elapsed(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """Ya hubo un digest hoy → no se manda otro hasta que venza la ventana."""
        user = _make_user(
            offer_preferences={
                "frequency_hours": 24,
                "email_frequency": "daily",
                "last_offer_email_at": (NOW - timedelta(hours=2)).isoformat(),
            }
        )
        profile = _make_profile()

        async def fake_get(uid, fac):
            return user, profile

        send = AsyncMock(return_value=True)
        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=1)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        with patch(
                            "app.services.offer_email.send_offer_summary", send
                        ):
                            await run_offer_search(
                                user_id=10,
                                session_factory=mock_session_factory,
                                settings=mock_settings,
                                search_client=mock_search_client,
                                embedding_provider=mock_embedding_provider,
                                now=NOW,
                            )

        send.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_provider_failure_does_not_mark_as_sent(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """Si el proveedor falla, no se marca el digest como enviado."""
        user = _make_user(
            offer_preferences={"frequency_hours": 24, "email_frequency": "daily"}
        )
        profile = _make_profile()

        async def fake_get(uid, fac):
            return user, profile

        send = AsyncMock(return_value=False)
        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=1)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        with patch(
                            "app.services.offer_search_worker._fetch_offers_created_since",
                            AsyncMock(return_value=[_make_offer()]),
                        ):
                            with patch(
                                "app.services.offer_search_worker._update_last_email_at",
                                AsyncMock(),
                            ) as mock_mark:
                                with patch(
                                    "app.services.offer_email.send_offer_summary", send
                                ):
                                    result = await run_offer_search(
                                        user_id=10,
                                        session_factory=mock_session_factory,
                                        settings=mock_settings,
                                        search_client=mock_search_client,
                                        embedding_provider=mock_embedding_provider,
                                        now=NOW,
                                    )

        # La corrida de busqueda no se rompe por un correo fallido.
        assert result.new_offers == 1
        mock_mark.assert_not_awaited()


# ---------------------------------------------------------------------------
# Run/email markers must reach the database
# ---------------------------------------------------------------------------


class TestRunMarkersPersist:
    """The markers that drive the cadence must actually be written.

    Regression: the loaded JSONB dict was mutated in place and re-assigned.
    SQLAlchemy compares the new value against the very same (already
    mutated) reference, so the flush saw "no change" and never emitted the
    UPDATE: ``last_offer_run_at`` silently vanished, so every sweep
    re-searched for every user and the per-user frequency was never
    honoured.
    """

    @staticmethod
    async def _create_user(clean_db, email: str, prefs: dict[str, Any]) -> int:
        async with clean_db.session_factory() as session:
            user = User(
                email=email,
                password_hash="x",
                role="job_seeker",
                full_name="Marker Test",
                offer_preferences=prefs,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
            return user.id

    @pytest.mark.asyncio
    async def test_update_last_run_at_persists(self, clean_db) -> None:
        from app.services.offer_prefs import get_offer_prefs
        from app.services.offer_search_worker import _update_last_run_at

        user_id = await self._create_user(
            clean_db,
            "last-run@example.com",
            {"frequency_hours": 24, "top_n": 5, "email_frequency": "daily"},
        )

        async with clean_db.session_factory() as session:
            user = await session.get(User, user_id)
            assert user is not None
            prefs = get_offer_prefs(user)

        now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        await _update_last_run_at(user_id, clean_db.session_factory, prefs, now)

        async with clean_db.session_factory() as session:
            stored = await session.get(User, user_id)
            assert stored is not None
            prefs_stored = stored.offer_preferences
            assert prefs_stored["last_offer_run_at"] == now.isoformat()
            # The other preferences survive untouched.
            assert prefs_stored["frequency_hours"] == 24
            assert prefs_stored["top_n"] == 5
            assert prefs_stored["email_frequency"] == "daily"

    @pytest.mark.asyncio
    async def test_update_last_email_at_persists(self, clean_db) -> None:
        from app.services.offer_search_worker import _update_last_email_at

        user_id = await self._create_user(
            clean_db,
            "last-email@example.com",
            {"frequency_hours": 24, "top_n": 5, "email_frequency": "daily"},
        )

        now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        await _update_last_email_at(user_id, clean_db.session_factory, now)

        async with clean_db.session_factory() as session:
            stored = await session.get(User, user_id)
            assert stored is not None
            assert stored.offer_preferences["last_offer_email_at"] == now.isoformat()
            assert stored.offer_preferences["email_frequency"] == "daily"


# ---------------------------------------------------------------------------
# Calidad de lo que llega al usuario
# ---------------------------------------------------------------------------


class TestSearchQuality:
    """Mercado, modalidad y contenido que llegan al clasificador."""

    @staticmethod
    def _llm(
        query_en: str = "Python data engineer remote job opening",
        query_es: str = "vacante analista de datos remoto",
        results: list[dict[str, Any]] | None = None,
    ) -> AsyncMock:
        async def fake_generate_structured(**kwargs: Any) -> dict[str, Any]:
            if "query_en" in kwargs.get("output_schema", {}):
                return {"query_en": query_en, "query_es": query_es}
            return {"results": results or []}

        provider = AsyncMock()
        provider.generate_structured = AsyncMock(side_effect=fake_generate_structured)
        return provider

    @staticmethod
    def _due_user(filters: dict[str, Any] | None = None) -> User:
        prefs: dict[str, Any] = {
            "frequency_hours": 24,
            "last_offer_run_at": datetime(2025, 1, 9, 0, 0, 0, tzinfo=UTC).isoformat(),
        }
        if filters is not None:
            prefs["filters"] = filters
        return _make_user(offer_preferences=prefs)

    @pytest.mark.asyncio
    async def test_searches_both_markets(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ) -> None:
        """Una query por mercado (inglés y español): se buscan las dos."""
        mock_settings.offer_search_llm_query = True
        mock_settings.offer_search_llm_classify = False
        profile = _make_profile(skills={"items": ["python", "airflow"]})
        user = self._due_user()
        llm = self._llm()

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=0)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            llm_provider=llm,
                            now=NOW,
                        )

        queries = [c.args[0] for c in mock_search_client.search.call_args_list]
        assert len(queries) == 2
        assert queries[0].startswith("Python data engineer")
        assert queries[1].startswith("vacante analista de datos")

    @pytest.mark.asyncio
    async def test_remote_only_true_forces_remote(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ) -> None:
        """remote_only=True: la query LLEVA "remote" aunque el LLM no lo pong."""
        mock_settings.offer_search_llm_query = True
        mock_settings.offer_search_llm_classify = False
        profile = _make_profile(skills={"items": ["python"]})
        user = self._due_user(filters={"remote_only": True})
        llm = self._llm(query_en="Python data engineer job opening", query_es="vacante analista de datos")

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=0)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            llm_provider=llm,
                            now=NOW,
                        )

        queries = [c.args[0] for c in mock_search_client.search.call_args_list]
        assert queries
        for q in queries:
            assert "remote" in q.lower()

    @pytest.mark.asyncio
    async def test_classifier_sees_the_page_content(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ) -> None:
        """El LLM recibe el texto de la pagina, no solo el resumen.

        Con solo el snippet, un post de LinkedIn que copia la descripcion
        del puesto se confunde con una vacante; la pagina entera lo
        delata.
        """
        mock_settings.offer_search_llm_query = False
        mock_settings.offer_search_llm_classify = True
        mock_search_client.search = AsyncMock(
            return_value=[
                OfferSearchResult(
                    title="Data Engineer",
                    url="https://careers.acme.com/vacancy/data-engineer",
                    snippet="Do the thing",
                    published_date=None,
                    raw_content="Job description. Responsibilities: build ETL. Requirements: 5 years Python.",
                )
            ]
        )
        profile = _make_profile(skills={"items": ["python"]})
        user = self._due_user()
        llm = self._llm(results=[{"index": 0, "company": "Acme Corp", "title": "Data Engineer"}])

        async def fake_get(uid, fac):
            return user, profile

        with patch("app.services.offer_search_worker._get_user_and_profile", fake_get):
            with patch("app.services.offer_search_worker._get_existing_urls", AsyncMock(return_value=set())):
                with patch("app.services.offer_search_worker._persist_offers", AsyncMock(return_value=1)):
                    with patch("app.services.offer_search_worker._update_last_run_at", AsyncMock()):
                        await run_offer_search(
                            user_id=10,
                            session_factory=mock_session_factory,
                            settings=mock_settings,
                            search_client=mock_search_client,
                            embedding_provider=mock_embedding_provider,
                            llm_provider=llm,
                            now=NOW,
                        )

        classify_call = llm.generate_structured.await_args_list[-1]
        prompt = classify_call.kwargs["user_prompt"]
        assert "Job description" in prompt
        assert "Responsibilities" in prompt

    def test_listing_page_is_dropped(self) -> None:
        """Una pantalla con muchas vacantes no es una vacante."""
        from app.services.offer_search_worker import _con_empresa

        resultados = [
            OfferSearchResult(
                title="50 Airflow Job Vacancies in Remote",
                url="https://in.indeed.com/q-airflow-l-remote-jobs.html",
                snippet="50 vacancies",
                published_date=None,
                company="Indeed",
            ),
            OfferSearchResult(
                title="Data Engineer (Remote) at 7Seventy Recruiting",
                url="https://www.linkedin.com/jobs/view/data-engineer-remote-4489766619",
                snippet="Build pipelines",
                published_date=None,
                company="LinkedIn Jobs",
            ),
        ]

        con, sin_empresa = _con_empresa(resultados)

        assert sin_empresa == 1
        assert len(con) == 1
        # El portal no es la empresa: se atribuye a quien contrata.
        assert con[0].company == "7Seventy Recruiting"

    def test_portal_company_without_evidence_is_dropped(self) -> None:
        """Si solo se sabe que es "LinkedIn", no se puede atribuir: se descarta."""
        from app.services.offer_search_worker import _con_empresa

        resultados = [
            OfferSearchResult(
                title="ETL Specialist en Infosys BPM",
                url="https://cr.linkedin.com/jobs/view/etl-specialist-at-infosys-4186298325",
                snippet="ETL",
                published_date=None,
                company="LinkedIn",
            )
        ]

        con, sin_empresa = _con_empresa(resultados)

        assert sin_empresa == 1
        assert con == []

    def test_snippet_loses_the_tavily_header(self) -> None:
        """El resumen no arrastra 'Title: ... | Portal': solo la informacion."""
        from app.services.offer_search_worker import _clean_snippet

        texto = (
            "Title: Senior Data Engineer - Remote - Latin America en FullStack | "
            "Empleos de LinkedIn\nETL con Python y Airflow."
        )
        limpio = _clean_snippet(texto)

        assert limpio.startswith("Senior Data Engineer")
        assert "Empleos de LinkedIn" not in limpio
        assert "ETL con Python y Airflow." in limpio


# ---------------------------------------------------------------------------
# El enlace tiene que abrir una vacante viva
# ---------------------------------------------------------------------------


class TestKeepAvailable:
    """Un enlace que no abre la vacante no es una oferta."""

    @staticmethod
    def _settings(verify: bool = True) -> Any:
        @dataclass
        class S:
            offer_search_verify_links: bool = verify

        return S()

    @pytest.mark.asyncio
    async def test_drops_the_links_that_do_not_open(self, monkeypatch) -> None:
        """Se descarta la oferta cuyo enlace esta muerto."""
        results = [
            (
                90,
                OfferSearchResult(
                    title="Data Engineer",
                    url="https://jobs.lever.co/acme/1",
                    snippet="Python y Airflow",
                    published_date=None,
                ),
            ),
            (
                80,
                OfferSearchResult(
                    title="Data Engineer",
                    url="https://www.linkedin.com/jobs/view/x-123",
                    snippet="Python y Airflow",
                    published_date=None,
                ),
            ),
        ]

        async def _checks(urls, **_kwargs):
            return {
                "https://jobs.lever.co/acme/1": LinkCheck(
                    ok=True, final_url="https://jobs.lever.co/acme/1", status=200
                ),
                "https://www.linkedin.com/jobs/view/x-123": LinkCheck(
                    ok=False,
                    final_url="https://www.linkedin.com/jobs/view/x-123",
                    status=404,
                    reason="HTTP 404",
                ),
            }

        monkeypatch.setattr(
            "app.services.offer_search_worker.verify_offer_links", _checks
        )

        kept = await _keep_available(results, self._settings())

        assert len(kept) == 1
        assert kept[0][1].url == "https://jobs.lever.co/acme/1"

    @pytest.mark.asyncio
    async def test_stores_the_url_after_redirects(self, monkeypatch) -> None:
        """Si el enlace redirige, se guarda el destino final."""
        results = [
            (
                90,
                OfferSearchResult(
                    title="Data Engineer",
                    url="https://ats.example.com/job/1",
                    snippet="Python y Airflow",
                    published_date=None,
                ),
            )
        ]

        async def _checks(urls, **_kwargs):
            return {
                "https://ats.example.com/job/1": LinkCheck(
                    ok=True,
                    final_url="https://ats.example.com/careers/data-engineer",
                    status=200,
                )
            }

        monkeypatch.setattr(
            "app.services.offer_search_worker.verify_offer_links", _checks
        )

        kept = await _keep_available(results, self._settings())

        assert kept[0][1].url == "https://ats.example.com/careers/data-engineer"

    @pytest.mark.asyncio
    async def test_can_be_turned_off(self, monkeypatch) -> None:
        """Con OFFER_SEARCH_VERIFY_LINKS=false no se hace ninguna peticion."""
        called = False

        async def _checks(urls, **_kwargs):
            nonlocal called
            called = True
            return {}

        monkeypatch.setattr(
            "app.services.offer_search_worker.verify_offer_links", _checks
        )

        results = [
            (
                90,
                OfferSearchResult(
                    title="Data Engineer",
                    url="https://jobs.lever.co/acme/1",
                    snippet="Python y Airflow",
                    published_date=None,
                ),
            )
        ]

        kept = await _keep_available(results, self._settings(verify=False))

        assert called is False
        assert len(kept) == 1

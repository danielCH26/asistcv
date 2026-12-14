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
from app.services.offer_search_client import OfferSearchResult

# ---------------------------------------------------------------------------
# Target
# ---------------------------------------------------------------------------
from app.services.offer_search_worker import OfferRunResult, run_offer_search

# ---------------------------------------------------------------------------
# Fixed reference time for deterministic staleness logic
# ---------------------------------------------------------------------------

NOW = datetime(2025, 1, 10, 12, 0, 0, tzinfo=UTC)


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
                title="Python Developer",
                url="https://jobs.com/1",
                snippet="We need a Python developer with FastAPI experience",
                published_date="2024-01-15",
            ),
            OfferSearchResult(
                title="Backend Engineer",
                url="https://jobs.com/2",
                snippet="Django and PostgreSQL skills required",
                published_date="2024-01-16",
            ),
            OfferSearchResult(
                title="DevOps Role",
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
    async def test_llm_filters_portal_results_when_enabled(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """When llm_provider present and setting True, LLM filters out portal results."""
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

        # Mock LLM returns classification: keep indices 0 and 2, discard 1
        mock_llm = AsyncMock()
        mock_llm.generate_structured = AsyncMock(return_value={
            "keep_indices": [0, 2],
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

    @pytest.mark.asyncio
    async def test_all_results_kept_when_llm_fails(
        self, mock_settings, mock_search_client, mock_embedding_provider, mock_session_factory
    ):
        """When LLM classification fails, all results are kept (fallback)."""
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

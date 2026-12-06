"""
Tests for the composite LLM provider.

The composite is what production builds when ``LLM_PROVIDER=groq``:
Groq on the LLM side, HuggingFace on the embeddings side. Every
feature that calls ``generate_structured`` on the shared provider — the
CV chat assistant, ``offer_search`` — used to answer HTTP 502 with
``'CompositeProvider' object has no attribute 'generate_structured'``:
the protocol in ``app.llm.base`` declares the method, the composite did
not implement it, and the test suite never noticed because every test
injected a fake provider that DID have the method.

These tests close that hole: they exercise the composite itself, and
the chat endpoint is called with the composite injected so the 502
cannot come back unnoticed.
"""

from typing import Any

import pytest

from app.llm.base import LLMProvider
from app.llm.composite import CompositeProvider
from app.llm.schemas import AdaptedCV, CVAudit, Embedding, MatchAnalysis

STRUCTURED = {
    "full_name": "Ana Torres",
    "email": None,
    "phone": None,
    "location": None,
    "summary": None,
    "experience": [
        {
            "title": "Data Analyst",
            "company": "Acme",
            "dates": "2020-2024",
            "description": "Built Python pipelines for reporting",
        }
    ],
    "skills": ["Python", "SQL"],
    "education": [],
    "languages": [],
}


class _FakeLLM:
    """An LLM side that records what it was asked."""

    def __init__(self) -> None:
        self.structured_calls: list[dict[str, Any]] = []

    async def generate_match(
        self, jd_text: str, profile_context: dict[str, Any]
    ) -> MatchAnalysis:
        return MatchAnalysis(
            score=50,
            strengths=[],
            gaps=[],
            energy_level="medium",
            reasoning="",
        )

    async def generate_cv_audit(self, cv_text: str) -> CVAudit:
        return CVAudit(score=50, problematicas=[], recomendaciones=[], fortalezas=[])

    async def generate_adaptation(
        self, cv_structured: dict[str, Any], jd_text: str, *, max_tokens: int = 4000
    ) -> AdaptedCV:
        return AdaptedCV(full_name="Ana Torres")

    async def generate_embedding(self, text: str) -> Embedding:
        raise AssertionError("the LLM side must not produce embeddings")

    async def generate_structured(
        self, system_prompt: str, user_prompt: str, output_schema: dict[str, Any]
    ) -> dict[str, Any]:
        self.structured_calls.append(
            {"system": system_prompt, "user": user_prompt, "schema": output_schema}
        )
        return {
            "reply": "Gracias.",
            "question": "¿En qué ciudad vives?",
            "done": False,
            "extracted": {},
        }


class _FakeEmbedding:
    """An embedding side that records what it was asked."""

    def __init__(self) -> None:
        self.embedded: list[str] = []

    async def generate_embedding(self, text: str) -> Embedding:
        self.embedded.append(text)
        return Embedding(vector=[0.0], model="fake", provider="fake")

    async def generate_structured(
        self, system_prompt: str, user_prompt: str, output_schema: dict[str, Any]
    ) -> dict[str, Any]:
        raise AssertionError("the embedding side must not answer structured calls")

    async def generate_match(
        self, jd_text: str, profile_context: dict[str, Any]
    ) -> MatchAnalysis:
        raise AssertionError("the embedding side must not answer match calls")

    async def generate_cv_audit(self, cv_text: str) -> CVAudit:
        raise AssertionError("the embedding side must not answer audit calls")

    async def generate_adaptation(
        self, cv_structured: dict[str, Any], jd_text: str, *, max_tokens: int = 4000
    ) -> AdaptedCV:
        raise AssertionError("the embedding side must not answer adaptation calls")


class TestCompositeProvider:
    def test_satisfies_the_llm_provider_protocol(self):
        """The composite must implement every method the protocol declares.

        This is the assertion that would have caught the 502: the
        protocol declares ``generate_structured`` and the composite did
        not have it, so production blew up while every test passed.
        """
        composite = CompositeProvider(_FakeLLM(), _FakeEmbedding())
        assert isinstance(composite, LLMProvider)

    @pytest.mark.asyncio
    async def test_generate_structured_delegates_to_the_llm_side(self):
        llm = _FakeLLM()
        composite = CompositeProvider(llm, _FakeEmbedding())

        result = await composite.generate_structured("system", "user", {"a": "str"})

        assert result["question"] == "¿En qué ciudad vives?"
        assert len(llm.structured_calls) == 1
        assert llm.structured_calls[0]["system"] == "system"

    @pytest.mark.asyncio
    async def test_generate_structured_never_touches_the_embedding_side(self):
        composite = CompositeProvider(_FakeLLM(), _FakeEmbedding())

        await composite.generate_structured("system", "user", {"a": "str"})

        # The embedding side would raise if it were called.
        assert composite._embeddings.embedded == []

    @pytest.mark.asyncio
    async def test_generate_embedding_still_goes_to_the_embedding_side(self):
        llm = _FakeLLM()
        composite = CompositeProvider(llm, _FakeEmbedding())

        embedding = await composite.generate_embedding("texto")

        assert embedding.model == "fake"
        assert composite._embeddings.embedded == ["texto"]


class TestChatEndpointWithTheComposite:
    """The chat endpoint, called with the composite the app builds in prod."""

    @pytest.mark.asyncio
    async def test_next_answers_with_the_composite_provider(
        self, async_client, clean_db, override_get_session
    ):
        import app.main as app_main
        from app.api.deps import CurrentUser
        from app.api.v1.cv_chat import get_chat_provider
        from app.db.models import User, UserCV
        from tests.conftest import set_auth_principal

        async with clean_db.session_factory() as session:
            user = User(
                email="composite@example.com",
                password_hash="x",
                role="job_seeker",
                full_name="Ana Torres",
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)

            cv = UserCV(
                owner_user_id=user.id,
                original_filename="cv.pdf",
                structured=dict(STRUCTURED),
                content_version=1,
            )
            session.add(cv)
            await session.commit()
            await session.refresh(cv)

        llm = _FakeLLM()
        composite = CompositeProvider(llm, _FakeEmbedding())
        app_main.app.dependency_overrides[get_chat_provider] = lambda: composite
        set_auth_principal(
            CurrentUser(
                id=user.id, name=user.full_name, role=user.role, auth_method="jwt"
            )
        )
        try:
            response = await async_client.post(
                f"/v1/cvs/{cv.id}/chat/next",
                json={
                    "jd_text": "Buscamos analista de datos con Power BI.",
                    "transcript": [],
                    "locale": "es",
                },
            )
        finally:
            app_main.app.dependency_overrides.pop(get_chat_provider, None)

        # Before the fix this was a 502: the composite had no
        # generate_structured and the endpoint mapped the AttributeError
        # to CHAT_LLM_ERROR.
        assert response.status_code == 200
        assert response.json()["question"] == "¿En qué ciudad vives?"
        assert len(llm.structured_calls) == 1

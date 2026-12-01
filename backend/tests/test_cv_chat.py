"""
Tests for the CV-completion chat: gap detection, patch application,
the agent turn parser, and the two endpoints.

The chat is the pre-adaptation interview. The invariants these tests
pin: the detector never asks for data the CV already has; the patch
never blanks existing data and never guesses where an experience note
belongs; the agent turn parser degrades unusable provider output to an
empty move instead of a 500; and the apply endpoint writes with the
same contract as the structured editor (content_version bump, no write
when nothing changed, 404 for another user's CV).
"""

from contextlib import asynccontextmanager
from typing import Any

import pytest

from app.api.deps import CurrentUser, get_current_user
from app.db.models import User, UserCV
from app.services.cv_chat_agent import parse_chat_turn, run_chat_turn
from app.services.cv_gaps import detect_gaps
from app.services.cv_patch import apply_patch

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


# === Detector ===


class TestDetectGaps:
    def test_a_sparse_cv_flags_everything(self):
        report = detect_gaps(STRUCTURED)
        kinds = [gap.kind for gap in report.gaps]
        assert "contact" in kinds
        assert "summary" in kinds
        # Solo 2 skills -> lista delgada
        assert "skills" in kinds
        # La entrada tiene descripción sin cifras
        assert "experience_achievements" in kinds
        assert report.entries_needing_achievements[0]["title"] == "Data Analyst"
        assert report.has_gaps

    def test_entries_without_dates_are_flagged(self):
        structured = dict(
            STRUCTURED,
            experience=[
                dict(STRUCTURED["experience"][0], dates=""),
            ],
        )
        kinds = [gap.kind for gap in detect_gaps(structured).gaps]
        assert "experience_dates" in kinds

    def test_a_complete_cv_has_no_gaps(self):
        structured = dict(
            STRUCTURED,
            email="ana@example.com",
            phone="+57 300 000 0000",
            location="Bogota",
            summary="Ingeniera de datos.",
            skills=["Python", "SQL", "Power BI"],
            experience=[
                dict(
                    STRUCTURED["experience"][0],
                    description="Built pipelines that cut reporting time 40%",
                )
            ],
        )
        report = detect_gaps(structured)
        assert report.gaps == []
        assert report.entries_needing_achievements == []
        assert not report.has_gaps

    def test_none_structured_is_a_sparse_cv(self):
        kinds = [gap.kind for gap in detect_gaps(None).gaps]
        assert "contact" in kinds
        assert "summary" in kinds


# === Patch ===


class TestApplyPatch:
    def test_sets_identity_fields_and_summary(self):
        data, applied, _skipped = apply_patch(
            dict(STRUCTURED),
            {
                "email": "ana@example.com",
                "phone": "+57 300 000 0000",
                "location": "Bogota",
                "summary": "Ingeniera de datos con foco en reporting.",
                "skills_add": [],
                "experience_notes": [],
            },
        )
        assert data["email"] == "ana@example.com"
        assert data["phone"] == "+57 300 000 0000"
        assert data["location"] == "Bogota"
        assert data["summary"].startswith("Ingeniera de datos")
        assert applied == 4

    def test_skills_are_deduped_case_insensitive(self):
        data, applied, skipped = apply_patch(
            dict(STRUCTURED),
            {
                "email": None,
                "skills_add": ["python", "Power BI", "ETL"],
                "experience_notes": [],
            },
        )
        # "python" ya estaba (mayúsculas distintas): skip, no duplicado.
        assert data["skills"] == ["Python", "SQL", "Power BI", "ETL"]
        assert applied == 2
        assert skipped == 1

    def test_experience_notes_append_to_the_matching_entry(self):
        data, applied, skipped = apply_patch(
            dict(STRUCTURED),
            {
                "experience_notes": [
                    {
                        "entry": "Data Analyst",
                        "bullet": "Reduje el tiempo de cierre 40%",
                    }
                ],
            },
        )
        description = data["experience"][0]["description"]
        assert "Reduje el tiempo de cierre 40%" in description
        assert applied == 1
        assert skipped == 0

    def test_a_note_without_a_matching_entry_is_skipped(self):
        data, applied, skipped = apply_patch(
            dict(STRUCTURED),
            {
                "experience_notes": [
                    {"entry": "Trabajo que no existe", "bullet": "Nada"}
                ],
            },
        )
        assert data["experience"][0]["description"] == STRUCTURED["experience"][0][
            "description"
        ]
        assert applied == 0
        assert skipped == 1

    def test_an_empty_patch_changes_nothing(self):
        original = dict(STRUCTURED)
        data, applied, _skipped = apply_patch(
            original, {"email": None, "skills_add": [], "experience_notes": []}
        )
        assert data == original
        assert applied == 0

    def test_none_structured_behaves_as_an_empty_cv(self):
        data, applied, _skipped = apply_patch(
            None,
            {
                "email": "a@b.co",
                "skills_add": ["SQL"],
                "experience_notes": [],
            },
        )
        assert data["email"] == "a@b.co"
        assert data["skills"] == ["SQL"]
        assert applied == 2


# === Agent turn parser ===


class TestParseChatTurn:
    def test_the_documented_shape(self):
        turn = parse_chat_turn(
            {
                "reply": "Gracias.",
                "question": "¿En qué ciudad vives?",
                "done": False,
                "extracted": {"email": "ana@example.com", "skills_add": ["Power BI"]},
            }
        )
        assert turn.question == "¿En qué ciudad vives?"
        assert turn.done is False
        assert turn.extracted.email == "ana@example.com"
        assert turn.extracted.skills_add == ["Power BI"]

    def test_done_without_question_closes_the_turn(self):
        turn = parse_chat_turn({"reply": "Listo", "question": "", "done": True})
        assert turn.done is True
        assert turn.question == ""

    def test_a_question_means_not_done(self):
        turn = parse_chat_turn(
            {"reply": "Ok", "question": "¿Cuál es tu email?", "done": False}
        )
        assert turn.done is False

    def test_top_level_patch_fields_are_repaired(self):
        """El agente dejó el parche en el nivel superior: se rescata."""
        turn = parse_chat_turn(
            {
                "reply": "Gracias",
                "question": "Siguiente",
                "done": "false",
                "email": "ana@example.com",
            }
        )
        assert turn.extracted.email == "ana@example.com"
        assert turn.done is False

    def test_unusable_output_degrades_to_an_empty_turn(self):
        turn = parse_chat_turn(None)
        assert turn.reply == ""
        assert turn.question == ""
        assert turn.done is True
        assert turn.extracted.is_empty()

    def test_done_as_spanish_string(self):
        turn = parse_chat_turn({"reply": "Listo", "question": "", "done": "sí"})
        assert turn.done is True


# === Agent turn against a provider ===


class _FakeProvider:
    def __init__(self, payload: dict[str, Any] | Exception) -> None:
        self._payload = payload
        self.calls: list[dict[str, Any]] = []

    async def generate_structured(
        self, system_prompt: str, user_prompt: str, output_schema: dict[str, Any]
    ) -> dict[str, Any]:
        self.calls.append(
            {"system": system_prompt, "user": user_prompt, "schema": output_schema}
        )
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class TestRunChatTurn:
    @pytest.mark.asyncio
    async def test_carries_cv_jd_and_transcript_in_the_prompt(self):
        provider = _FakeProvider(
            {"reply": "Gracias", "question": "¿Email?", "done": False, "extracted": {}}
        )
        turn = await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text="Buscamos analista de datos con Power BI.",
            transcript=[
                {"role": "agent", "text": "Hola"},
                {"role": "user", "text": "Vivo en Bogota"},
            ],
            locale="es",
        )
        assert turn.question == "¿Email?"
        prompt = provider.calls[0]["user"]
        assert "Buscamos analista de datos" in prompt
        assert "USUARIO: Vivo en Bogota" in prompt
        assert "Temas pendientes" in prompt
        # El sistema prohíbe sugerir datos: la regla de honestidad viaja en cada turno.
        assert "NUNCA" in provider.calls[0]["system"]

    @pytest.mark.asyncio
    async def test_provider_errors_propagate(self):
        provider = _FakeProvider(RuntimeError("groq down"))
        with pytest.raises(RuntimeError):
            await run_chat_turn(
                provider,
                structured=STRUCTURED,
                jd_text="",
                transcript=[],
            )


# === Endpoints ===


def _make_current_user(user: User) -> CurrentUser:
    return CurrentUser(
        id=user.id, name=user.full_name, role=user.role, auth_method="jwt"
    )


@asynccontextmanager
async def _override_current_user(user: User):
    import app.main as app_main

    current = _make_current_user(user)
    app_main.app.dependency_overrides[get_current_user] = lambda: current
    try:
        yield current
    finally:
        app_main.app.dependency_overrides.pop(get_current_user, None)


@asynccontextmanager
async def _override_chat_provider(provider: Any):
    import app.main as app_main
    from app.api.v1.cv_chat import get_chat_provider

    app_main.app.dependency_overrides[get_chat_provider] = lambda: provider
    try:
        yield provider
    finally:
        app_main.app.dependency_overrides.pop(get_chat_provider, None)


async def _seed_user_and_cv(clean_db, email: str) -> tuple[User, UserCV]:
    async with clean_db.session_factory() as session:
        user = User(
            email=email,
            password_hash="x",
            role="job_seeker",
            full_name=email.split("@")[0].title(),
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
        return user, cv


class TestChatEndpoints:
    @pytest.mark.asyncio
    async def test_next_returns_the_agent_question(
        self, async_client, clean_db, override_get_session
    ):
        user, cv = await _seed_user_and_cv(clean_db, "chatnext@example.com")
        provider = _FakeProvider(
            {
                "reply": "Gracias.",
                "question": "¿En qué ciudad vives?",
                "done": False,
                "extracted": {},
            }
        )

        async with _override_current_user(user), _override_chat_provider(provider):
            response = await async_client.post(
                f"/v1/cvs/{cv.id}/chat/next",
                json={"jd_text": "", "transcript": [], "locale": "es"},
            )

        assert response.status_code == 200
        body = response.json()
        assert body["question"] == "¿En qué ciudad vives?"
        assert body["done"] is False

    @pytest.mark.asyncio
    async def test_next_maps_provider_errors_to_502(
        self, async_client, clean_db, override_get_session
    ):
        user, cv = await _seed_user_and_cv(clean_db, "chatfail@example.com")

        async with _override_current_user(user), _override_chat_provider(
            _FakeProvider(RuntimeError("groq down"))
        ):
            response = await async_client.post(
                f"/v1/cvs/{cv.id}/chat/next",
                json={"jd_text": "", "transcript": [], "locale": "es"},
            )

        assert response.status_code == 502
        assert response.json()["detail"] == "CHAT_LLM_ERROR"

    @pytest.mark.asyncio
    async def test_apply_merges_and_bumps_content_version(
        self, async_client, clean_db, override_get_session
    ):
        user, cv = await _seed_user_and_cv(clean_db, "chatapply@example.com")

        async with _override_current_user(user):
            response = await async_client.post(
                f"/v1/cvs/{cv.id}/chat/apply",
                json={
                    "patch": {
                        "email": "ana@example.com",
                        "summary": "Ingeniera de datos.",
                        "skills_add": ["Power BI"],
                        "experience_notes": [
                            {
                                "entry": "Data Analyst",
                                "bullet": "Reduje el tiempo de cierre 40%",
                            }
                        ],
                    }
                },
            )

        assert response.status_code == 200
        body = response.json()
        assert body["applied"] >= 4

        async with clean_db.session_factory() as session:
            row = await session.get(UserCV, cv.id)
            assert row is not None
            assert row.structured["email"] == "ana@example.com"
            assert row.structured["summary"].startswith("Ingeniera de datos")
            assert "Power BI" in row.structured["skills"]
            assert "Reduje el tiempo de cierre 40%" in row.structured["experience"][0][
                "description"
            ]
            # El bump invalida adaptaciones cacheadas de la versión anterior.
            assert row.content_version == cv.content_version + 1

    @pytest.mark.asyncio
    async def test_apply_without_changes_does_not_bump(
        self, async_client, clean_db, override_get_session
    ):
        user, cv = await _seed_user_and_cv(clean_db, "chatnoop@example.com")

        async with _override_current_user(user):
            response = await async_client.post(
                f"/v1/cvs/{cv.id}/chat/apply",
                json={"patch": {"skills_add": ["Python"]}},  # ya estaba
            )

        assert response.status_code == 200
        assert response.json()["applied"] == 0
        assert response.json()["skipped"] == 1

        async with clean_db.session_factory() as session:
            row = await session.get(UserCV, cv.id)
            assert row is not None
            assert row.content_version == cv.content_version

    @pytest.mark.asyncio
    async def test_apply_to_another_users_cv_is_404(
        self, async_client, clean_db, override_get_session
    ):
        owner, cv = await _seed_user_and_cv(clean_db, "chatowner@example.com")
        other = await _seed_user_and_cv(clean_db, "chatother@example.com")

        async with _override_current_user(other[0]):
            response = await async_client.post(
                f"/v1/cvs/{cv.id}/chat/apply",
                json={"patch": {"email": "hijack@example.com"}},
            )

        assert response.status_code == 404
        assert response.json()["detail"] == "CV_NOT_FOUND"

    @pytest.mark.asyncio
    async def test_next_requires_auth(self, async_client, clean_db, override_get_session):
        user, cv = await _seed_user_and_cv(clean_db, "chatnoauth@example.com")

        response = await async_client.post(
            f"/v1/cvs/{cv.id}/chat/next",
            json={"jd_text": "", "transcript": [], "locale": "es"},
        )

        assert response.status_code in (401, 403)

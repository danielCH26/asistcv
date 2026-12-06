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

# La entrevista es guiada por la vacante: sin JD no hay preguntas.
JD = "Buscamos analista de datos con Power BI y modelado dimensional."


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


class TestDetectGapsWithKnownExtraction:
    """What the chat already confirmed is not a gap anymore.

    The chat writes the CV only at the END of the interview, so the
    detector sees the same missing fields turn after turn. The chat
    therefore sends what it already extracted, and the detector subtracts
    it: without this the agent keeps asking for the city the user
    already gave.
    """

    def test_confirmed_fields_leave_the_contact_gap(self):
        known = {
            "email": "ana@example.com",
            "phone": "+57 300 000 0000",
            "location": "Bogota",
        }
        report = detect_gaps(STRUCTURED, known)
        kinds = [gap.kind for gap in report.gaps]
        assert "contact" not in kinds

    def test_only_the_still_missing_contact_fields_are_asked(self):
        report = detect_gaps(STRUCTURED, {"email": "ana@example.com"})
        contact = next(gap for gap in report.gaps if gap.kind == "contact")
        assert "email" not in contact.detail
        assert "teléfono" in contact.detail
        assert "ciudad" in contact.detail

    def test_a_confirmed_summary_is_not_asked_again(self):
        report = detect_gaps(STRUCTURED, {"summary": "Ingeniera de datos."})
        kinds = [gap.kind for gap in report.gaps]
        assert "summary" not in kinds

    def test_skills_confirmed_in_the_chat_count_towards_the_minimum(self):
        report = detect_gaps(STRUCTURED, {"skills_add": ["Power BI"]})
        kinds = [gap.kind for gap in report.gaps]
        # El CV trae Python y SQL; con Power BI ya son tres.
        assert "skills" not in kinds

    def test_an_achievement_already_declared_covers_its_entry(self):
        known = {
            "experience_notes": [
                {
                    "entry": "Data Analyst",
                    "bullet": "Reduced the billing cycle 40%",
                }
            ]
        }
        report = detect_gaps(STRUCTURED, known)
        assert report.entries_needing_achievements == []
        kinds = [gap.kind for gap in report.gaps]
        assert "experience_achievements" not in kinds

    def test_without_the_extraction_the_gap_is_still_there(self):
        report = detect_gaps(STRUCTURED, {})
        kinds = [gap.kind for gap in report.gaps]
        assert "contact" in kinds
        assert "summary" in kinds
        assert "experience_achievements" in kinds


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

    def test_a_repeated_bullet_is_not_written_twice(self):
        """El mismo logro no puede quedar dos veces en la hoja de vida."""
        base = {
            **STRUCTURED,
            "experience": [
                {
                    **STRUCTURED["experience"][0],
                    "description": "Reduje el tiempo de cierre 40% automatizando la conciliacion",
                }
            ],
        }
        data, applied, skipped = apply_patch(
            base,
            {
                "experience_notes": [
                    {
                        "entry": "Data Analyst",
                        "bullet": "Reduje el tiempo de cierre 40% automatizando la conciliacion",
                    },
                    {
                        "entry": "Data Analyst",
                        "bullet": "Reduje el tiempo de cierre 40%",
                    },
                ]
            },
        )
        description = data["experience"][0]["description"]
        assert description.count("Reduje el tiempo de cierre 40%") == 1
        assert applied == 0
        assert skipped == 2

    def test_two_different_achievements_with_the_same_number_are_kept(self):
        """Compartir una cifra NO es repetir un logro: nada real se descarta."""
        data, applied, skipped = apply_patch(
            STRUCTURED,
            {
                "experience_notes": [
                    {"entry": "Data Analyst", "bullet": "Reduje el tiempo de cierre 40%"},
                    {
                        "entry": "Data Analyst",
                        "bullet": "Aumente 40% los usuarios activos",
                    },
                ]
            },
        )
        description = data["experience"][0]["description"]
        assert "Reduje el tiempo de cierre 40%" in description
        assert "Aumente 40% los usuarios activos" in description
        assert applied == 2
        assert skipped == 0

    def test_an_enriched_bullet_replaces_the_shorter_one(self):
        """El mismo logro, ya con cifras, NO puede quedar dos veces."""
        base = {
            **STRUCTURED,
            "experience": [
                {
                    **STRUCTURED["experience"][0],
                    "description": "Reduje el tiempo de consolidacion de reportes",
                }
            ],
        }
        data, applied, skipped = apply_patch(
            base,
            {
                "experience_notes": [
                    {
                        "entry": "Data Analyst",
                        "bullet": (
                            "Reduje el tiempo de consolidacion de reportes de "
                            "2 dias a 20 minutos automatizando el proceso"
                        ),
                    }
                ]
            },
        )
        description = data["experience"][0]["description"]
        # Una sola linea, con la version completa (la corta queda absorbida).
        assert description.count("Reduje el tiempo de consolidacion") == 1
        assert "20 minutos" in description
        assert applied == 1
        assert skipped == 0

    def test_an_enriched_bullet_with_other_words_replaces_the_old_one(self):
        """El mismo logro redactado de otra forma tampoco puede quedar dos veces."""
        base = {
            **STRUCTURED,
            "experience": [
                {
                    **STRUCTURED["experience"][0],
                    "description": "Redujo el tiempo de consolidacion de reportes",
                }
            ],
        }
        data, applied, skipped = apply_patch(
            base,
            {
                "experience_notes": [
                    {
                        "entry": "Data Analyst",
                        "bullet": (
                            "Reduje el tiempo de consolidacion de reportes de "
                            "2 dias a 20 minutos al automatizar el proceso"
                        ),
                    }
                ]
            },
        )
        description = data["experience"][0]["description"]
        assert description.count("consolidacion de reportes") == 1
        assert "20 minutos" in description
        assert applied == 1
        assert skipped == 0

    def test_a_shorter_bullet_does_not_replace_the_existing_one(self):
        """Un bullet que dice menos no puede borrar lo que ya estaba."""
        base = {
            **STRUCTURED,
            "experience": [
                {
                    **STRUCTURED["experience"][0],
                    "description": "Redujo el tiempo de consolidacion de reportes",
                }
            ],
        }
        data, applied, skipped = apply_patch(
            base,
            {
                "experience_notes": [
                    {
                        "entry": "Data Analyst",
                        "bullet": "Redujo el tiempo de consolidacion",
                    }
                ]
            },
        )
        description = data["experience"][0]["description"]
        assert "Redujo el tiempo de consolidacion de reportes" in description
        assert applied == 0
        assert skipped == 1

    def test_a_different_achievement_with_overlapping_words_is_kept(self):
        """Dos logros distintos NO se fusionan: se perdería un dato del usuario."""
        base = {
            **STRUCTURED,
            "experience": [
                {
                    **STRUCTURED["experience"][0],
                    "description": "Redujo el tiempo de consolidacion de reportes",
                }
            ],
        }
        data, applied, skipped = apply_patch(
            base,
            {
                "experience_notes": [
                    {
                        "entry": "Data Analyst",
                        "bullet": "Reduje el costo de la consolidacion de reportes en 30%",
                    }
                ]
            },
        )
        description = data["experience"][0]["description"]
        assert "Redujo el tiempo de consolidacion de reportes" in description
        assert "Reduje el costo de la consolidacion de reportes en 30%" in description
        assert applied == 1
        assert skipped == 0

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

    def test_languages_add_writes_name_and_level(self):
        """El idioma declarado queda como {name, level} para el exportador."""
        data, applied, _skipped = apply_patch(
            dict(STRUCTURED),
            {
                "languages_add": [{"name": "Inglés", "level": "Avanzado"}],
            },
        )
        assert {"name": "Inglés", "level": "Avanzado"} in data["languages"]
        assert applied == 1

    def test_an_existing_language_upgrades_its_level(self):
        """Idioma repetido no se duplica: el nivel nuevo lo mejora."""
        base = dict(
            STRUCTURED,
            languages=[{"name": "Inglés", "level": "Intermedio"}],
        )
        data, applied, skipped = apply_patch(
            base,
            {"languages_add": [{"name": "inglés", "level": "Avanzado"}]},
        )
        assert data["languages"] == [{"name": "Inglés", "level": "Avanzado"}]
        assert applied == 1
        assert skipped == 0

    def test_a_repeated_language_with_the_same_level_is_skipped(self):
        base = dict(
            STRUCTURED,
            languages=[{"name": "Inglés", "level": "Avanzado"}],
        )
        data, applied, skipped = apply_patch(
            base,
            {"languages_add": [{"name": "Inglés", "level": "Avanzado"}]},
        )
        assert applied == 0
        assert skipped == 1

    def test_a_language_without_name_is_skipped(self):
        data, applied, skipped = apply_patch(
            dict(STRUCTURED),
            {"languages_add": [{"level": "Avanzado"}]},
        )
        assert data["languages"] == []
        assert applied == 0
        assert skipped == 1

    def test_a_confirmed_skill_lands_even_with_a_long_skill_list(self):
        """Una habilidad confirmada SIEMPRE se guarda.

        Regresión: el tope de habilidades (30) coincidía con el tamaño
        de la lista de un CV real, así que la habilidad que el chat
        acababa de confirmar ("uso a diario Claude") se descartaba en
        silencio mientras el chat decía haberla guardado.
        """
        structured = dict(
            STRUCTURED,
            skills=[f"Skill {index}" for index in range(30)],
        )
        data, applied, skipped = apply_patch(structured, {"skills_add": ["Claude"]})

        assert applied == 1
        assert skipped == 0
        assert "Claude" in data["skills"]

    def test_a_skill_is_skipped_when_the_list_is_full(self):
        """Con la lista llena, la habilidad se omite (y se reporta)."""
        from app.services.cv_patch import MAX_SKILLS

        structured = dict(
            STRUCTURED,
            skills=[f"Skill {index}" for index in range(MAX_SKILLS)],
        )
        data, applied, skipped = apply_patch(structured, {"skills_add": ["Claude"]})

        assert applied == 0
        assert skipped == 1
        assert "Claude" not in data["skills"]


# === Agent turn parser ===


class TestParseChatTurn:
    def test_the_documented_shape(self):
        turn = parse_chat_turn(
            {
                "reply": "Gracias.",
                "question": "¿En qué ciudad vives?",
                "done": False,
                "extracted": {
                    "email": "ana@example.com",
                    "skills_add": ["Power BI"],
                    "languages_add": [{"name": "Inglés", "level": "Avanzado"}],
                },
            }
        )
        assert turn.question == "¿En qué ciudad vives?"
        assert turn.done is False
        assert turn.extracted.email == "ana@example.com"
        assert turn.extracted.skills_add == ["Power BI"]
        assert turn.extracted.languages_add == [
            {"name": "Inglés", "level": "Avanzado"}
        ]

    def test_an_empty_patch_with_no_extraction_is_empty(self):
        turn = parse_chat_turn(
            {"reply": "Ok", "question": "¿Siguiente?", "done": False, "extracted": {}}
        )
        assert turn.extracted.is_empty() is True

    def test_languages_alone_are_not_empty(self):
        """Un idioma declarado es extracción: el parche no se descarta."""
        turn = parse_chat_turn(
            {
                "reply": "Perfecto",
                "question": "",
                "done": True,
                "extracted": {
                    "languages_add": [{"name": "Inglés", "level": "Avanzado"}]
                },
            }
        )
        assert turn.extracted.is_empty() is False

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
            jd_text=JD,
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
        # Y prohíbe sacar dos veces el mismo dato: un logro repetido con
        # otras palabras terminaba dos veces en la hoja de vida.
        assert "NO extraigas dos veces el mismo dato" in provider.calls[0]["system"]

    @pytest.mark.asyncio
    async def test_the_interview_only_covers_vacancy_requirements(self):
        """Con JD, los temas son los requisitos de la vacante: nada de
        contacto, perfil ni logros genéricos (se leían como verificación
        de identidad)."""
        provider = _FakeProvider(
            {"reply": "", "question": "¿Usaste Power BI?", "done": False, "extracted": {}}
        )
        await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text=JD,
            transcript=[],
            locale="es",
        )
        prompt = provider.calls[0]["user"]
        assert "vacancy_requirements" in prompt
        # Ningún tema estructural ni de calidad llega al prompt.
        for kind in ("contact", "summary", "skills", "experience_dates", "experience_achievements"):
            assert f"- {kind}:" not in prompt
        # Y el sistema lo prohíbe explícitamente.
        system = provider.calls[0]["system"]
        assert "NUNCA preguntes por email, teléfono, ciudad" in system

    @pytest.mark.asyncio
    async def test_the_agent_must_cover_every_requirement(self):
        """La entrevista pide TODOS los requisitos de la vacante que el CV
        no muestra: las brechas del usuario tienen que salir como
        preguntas, no quedarse sin preguntar."""
        provider = _FakeProvider(
            {"reply": "", "question": "¿Usaste Django?", "done": False, "extracted": {}}
        )
        await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text=JD,
            transcript=[],
            locale="es",
        )
        system = provider.calls[0]["system"]
        assert "COBERTURA COMPLETA" in system
        # Y la herramienta confirmada va a skills_add, no a un bullet.
        assert "skills_add" in system
        # Las brechas confirmadas se piden en su propio campo.
        assert "gaps_confirmed" in provider.calls[0]["schema"]["extracted"]

    @pytest.mark.asyncio
    async def test_the_confirmed_gaps_are_shown_to_the_agent(self):
        """Una brecha ya confirmada no se vuelve a preguntar."""
        provider = _FakeProvider(
            {"reply": "", "question": "¿Algo más?", "done": False, "extracted": {}}
        )
        await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text=JD,
            transcript=[],
            locale="es",
            known={"gaps_confirmed": ["Django", "Vue.js"]},
        )
        prompt = provider.calls[0]["user"]
        assert "brechas ya confirmadas" in prompt
        assert "Django" in prompt
        assert "Vue.js" in prompt

    @pytest.mark.asyncio
    async def test_the_interview_closes_when_the_question_limit_is_reached(self):
        from app.services.cv_chat_agent import MAX_QUESTIONS

        provider = _FakeProvider(
            {"reply": "Cerramos", "question": "¿Otra cosa?", "done": False, "extracted": {}}
        )
        transcript = [
            {"role": "agent", "text": f"¿Requisito {index}?"}
            for index in range(MAX_QUESTIONS)
        ]
        turn = await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text=JD,
            transcript=transcript,
            locale="es",
        )
        assert turn.done is True
        assert turn.question == ""
        # Y el prompt le avisa al modelo que cierre con las brechas.
        assert "Límite de preguntas alcanzado" in provider.calls[0]["user"]

    @pytest.mark.asyncio
    async def test_the_agent_does_not_ask_the_same_question_twice(self):
        """Una pregunta repetida cierra la entrevista en vez de gastar
        otro turno del usuario."""
        provider = _FakeProvider(
            {
                "reply": "Entendido.",
                "question": "¿Tienes experiencia con FastMCP, LangFuse u OpenRouter?",
                "done": False,
                "extracted": {},
            }
        )
        transcript = [
            {"role": "agent", "text": "¿Tienes experiencia con FastMCP, LangFuse u OpenRouter?"},
            {"role": "user", "text": "No tengo esa experiencia."},
        ]
        turn = await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text=JD,
            transcript=transcript,
            locale="es",
        )
        assert turn.done is True
        assert turn.question == ""

    @pytest.mark.asyncio
    async def test_the_closing_message_lists_the_gaps(self):
        """El cierre dice qué requisitos de la vacante faltan: los puntos
        de mejora del CV."""
        provider = _FakeProvider(
            {"reply": "Listo, ya revisamos todo.", "question": "", "done": True, "extracted": {}}
        )
        turn = await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text=JD,
            transcript=[],
            locale="es",
            known={"gaps_confirmed": ["Django", "Vue.js"]},
        )
        assert turn.done is True
        assert "Django" in turn.reply
        assert "Vue.js" in turn.reply

    @pytest.mark.asyncio
    async def test_the_gaps_confirmed_in_the_last_answer_are_listed(self):
        """La brecha que el usuario acaba de confirmar también se lista."""
        provider = _FakeProvider(
            {
                "reply": "Entendido, lo anoto como una brecha.",
                "question": "",
                "done": True,
                "extracted": {"gaps_confirmed": ["FastMCP"]},
            }
        )
        turn = await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text=JD,
            transcript=[],
            locale="es",
        )
        assert turn.done is True
        assert "FastMCP" in turn.reply

    @pytest.mark.asyncio
    async def test_without_a_jd_there_is_no_interview(self):
        """Sin vacante no se pregunta nada y no se gasta una llamada al LLM."""
        provider = _FakeProvider(
            {"reply": "Hola", "question": "¿En qué ciudad vives?", "done": False, "extracted": {}}
        )
        turn = await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text="",
            transcript=[],
            locale="es",
        )
        assert turn.done is True
        assert turn.question == ""
        assert turn.extracted.is_empty()
        assert provider.calls == []

    @pytest.mark.asyncio
    async def test_a_blank_jd_is_not_a_vacancy(self):
        provider = _FakeProvider({"reply": "", "question": "¿?", "done": False})
        turn = await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text="   \n  ",
            transcript=[],
            locale="en",
        )
        assert turn.done is True
        assert "job description" in turn.reply
        assert provider.calls == []

    @pytest.mark.asyncio
    async def test_a_long_transcript_is_windowed_to_recent_messages(self):
        """Entrevistas largas: solo las últimas 32 llegan al prompt.

        Una JD real produjo una entrevista de 30+ mensajes y ahora la
        cobertura de requisitos alarga la conversación: el agente
        necesita la reciente, no el historial completo.
        """
        provider = _FakeProvider(
            {"reply": "", "question": "¿Siguiente?", "done": False, "extracted": {}}
        )
        transcript = [
            {"role": "agent", "text": f"Pregunta antigua numero {i}?"}
            for i in range(1, 34)
        ] + [{"role": "user", "text": "La respuesta mas reciente del usuario"}]
        await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text=JD,
            transcript=transcript,
            locale="es",
        )
        prompt = provider.calls[0]["user"]
        assert "La respuesta mas reciente del usuario" in prompt
        # 34 mensajes -> la ventana de 32 descarta los más antiguos.
        assert "Pregunta antigua numero 1?" not in prompt
        assert "Pregunta antigua numero 33?" in prompt

    @pytest.mark.asyncio
    async def test_provider_errors_propagate(self):
        provider = _FakeProvider(RuntimeError("groq down"))
        with pytest.raises(RuntimeError):
            await run_chat_turn(
                provider,
                structured=STRUCTURED,
                jd_text=JD,
                transcript=[],
            )

    @pytest.mark.asyncio
    async def test_the_prompt_carries_what_the_chat_already_confirmed(self):
        provider = _FakeProvider(
            {"reply": "Gracias", "question": "¿Y tu perfil?", "done": False, "extracted": {}}
        )
        known = {
            "email": "ana@example.com",
            "location": "Bogota",
            "experience_notes": [
                {"entry": "Data Analyst", "bullet": "Reduje el cierre 40%"}
            ],
        }
        await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text=JD,
            transcript=[],
            known=known,
        )
        prompt = provider.calls[0]["user"]
        # El agente ve lo que ya esta confirmado, para no preguntar de nuevo.
        assert "Ya confirmado por el usuario" in prompt
        assert "ana@example.com" in prompt
        assert "Reduje el cierre 40%" in prompt

    @pytest.mark.asyncio
    async def test_a_repeated_question_warns_the_agent_to_move_on(self):
        """Si el agente repite la pregunta, el prompt le dice que no lo haga."""
        provider = _FakeProvider(
            {"reply": "Gracias", "question": "¿Email?", "done": False, "extracted": {}}
        )
        await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text=JD,
            transcript=[
                {"role": "agent", "text": "¿Cuál es tu correo electrónico?"},
                {"role": "user", "text": "No sé"},
                {"role": "agent", "text": "¿Cuál es tu correo electrónico?"},
            ],
        )
        prompt = provider.calls[0]["user"]
        assert "No la repitas" in prompt
        assert "cambia de tema o cierra" in prompt

    @pytest.mark.asyncio
    async def test_different_questions_do_not_warn_the_agent(self):
        """El aviso NO aparece cuando el agente avanza de tema."""
        provider = _FakeProvider(
            {"reply": "Gracias", "question": "¿Email?", "done": False, "extracted": {}}
        )
        await run_chat_turn(
            provider,
            structured=STRUCTURED,
            jd_text=JD,
            transcript=[
                # El cliente manda el reconocimiento y la pregunta como dos
                # mensajes: el aviso no debe dispararse por eso.
                {"role": "agent", "text": "Listo, anoto tu correo"},
                {"role": "agent", "text": "¿Cuál es tu correo electrónico?"},
                {"role": "user", "text": "ana@example.com"},
                {"role": "agent", "text": "¿Cuál es tu número de teléfono?"},
            ],
        )
        assert "No la repitas" not in provider.calls[0]["user"]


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
                json={"jd_text": JD, "transcript": [], "locale": "es"},
            )

        assert response.status_code == 200
        body = response.json()
        assert body["question"] == "¿En qué ciudad vives?"
        assert body["done"] is False

    @pytest.mark.asyncio
    async def test_next_without_a_jd_closes_the_interview(
        self, async_client, clean_db, override_get_session
    ):
        """Sin vacante el turno se cierra sin llamar al modelo."""
        user, cv = await _seed_user_and_cv(clean_db, "chatnojd@example.com")
        provider = _FakeProvider(
            {"reply": "Hola", "question": "¿En qué ciudad vives?", "done": False}
        )

        async with _override_current_user(user), _override_chat_provider(provider):
            response = await async_client.post(
                f"/v1/cvs/{cv.id}/chat/next",
                json={"jd_text": "", "transcript": [], "locale": "es"},
            )

        assert response.status_code == 200
        body = response.json()
        assert body["done"] is True
        assert body["question"] == ""
        assert provider.calls == []

    @pytest.mark.asyncio
    async def test_next_accepts_transcripts_longer_than_the_window(
        self, async_client, clean_db, override_get_session
    ):
        """La ventana la aplica el backend, no un 422 al cliente.

        Una entrevista real de 30+ mensajes moría con 422 porque el esquema
        capaba el transcript exactamente en la ventana del agente.
        """
        user, cv = await _seed_user_and_cv(clean_db, "chatlong@example.com")
        provider = _FakeProvider(
            {"reply": "Gracias", "question": "¿Siguiente?", "done": False, "extracted": {}}
        )
        transcript = [
            {"role": "agent" if i % 2 == 0 else "user", "text": f"mensaje {i}"}
            for i in range(40)
        ]

        async with _override_current_user(user), _override_chat_provider(provider):
            response = await async_client.post(
                f"/v1/cvs/{cv.id}/chat/next",
                json={"jd_text": JD, "transcript": transcript, "locale": "es"},
            )

        assert response.status_code == 200
        # Al modelo solo llega la ventana reciente (32 mensajes).
        prompt = provider.calls[0]["user"]
        assert "mensaje 39" in prompt
        assert "mensaje 0" not in prompt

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
                json={"jd_text": JD, "transcript": [], "locale": "es"},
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

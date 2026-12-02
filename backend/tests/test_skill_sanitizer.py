"""
Tests for the skill shape guard.

The guard exists because the honesty validator accepts a skill that
CONTAINS a source skill ("Desarrollo de APIs REST con Python" contains
"Python"), which is how an adapted CV ends up with the whole CV in
HABILIDADES. These tests pin what survives and what is dropped.
"""

from app.services.skill_sanitizer import (
    equals_source_skill,
    guarded_skills,
    is_skill_name,
    matches_source_skill,
    sanitize_skills,
)


class TestIsSkillName:
    def test_accepts_technology_names(self):
        assert is_skill_name("FastAPI")
        assert is_skill_name("CI/CD")
        assert is_skill_name("Machine Learning")
        assert is_skill_name("Node.js")
        assert is_skill_name("PostgreSQL")

    def test_rejects_phrases(self):
        # Más de cuatro palabras: es un bullet, no una habilidad.
        assert not is_skill_name("Desarrollo de APIs REST con Python")
        assert not is_skill_name("Manejo de bases de datos relacionales")

    def test_rejects_metrics(self):
        assert not is_skill_name("Reduccion de costos 40%")
        assert not is_skill_name("40%")
        assert not is_skill_name("$3M en ingresos")

    def test_keeps_version_like_names(self):
        # "ISO 27001" y "Python 3" son nombres, no métricas.
        assert is_skill_name("ISO 27001")
        assert is_skill_name("Python 3")

    def test_rejects_sentence_punctuation(self):
        assert not is_skill_name("Python,")
        assert not is_skill_name("FastAPI.")
        assert not is_skill_name("Scrum:")

    def test_rejects_line_breaks_and_empty_values(self):
        assert not is_skill_name("Python\nFastAPI")
        assert not is_skill_name("")
        assert not is_skill_name("   ")
        assert not is_skill_name(None)  # type: ignore[arg-type]
        assert not is_skill_name(42)  # type: ignore[arg-type]

    def test_rejects_a_very_long_phrase(self):
        assert not is_skill_name("A" * 80)


class TestSourceMatching:
    def test_matches_a_skill_contained_in_a_source_skill(self):
        assert matches_source_skill("React", ["ReactJS", "Python"])
        assert matches_source_skill("Python", ["Python"])

    def test_does_not_match_a_skill_that_contains_the_source_one(self):
        # La dirección importa: esta es la puerta que se cierra.
        assert not matches_source_skill(
            "Desarrollo de APIs REST con Python", ["Python"]
        )

    def test_equality_is_exact(self):
        assert equals_source_skill("Python", ["Java", "Python"])
        assert not equals_source_skill("Pyth", ["Python"])


class TestSanitizeSkills:
    def test_keeps_the_names_and_drops_the_phrases(self):
        kept, dropped = sanitize_skills(
            ["Python", "Desarrollo de APIs REST con Python", "FastAPI"]
        )
        assert kept == ["Python", "FastAPI"]
        assert dropped == ["Desarrollo de APIs REST con Python"]

    def test_drops_a_skill_that_merely_contains_a_source_one(self):
        kept, dropped = sanitize_skills(
            ["Desarrollo de APIs con Python"], source_skills=["Python"]
        )
        assert kept == []
        assert dropped == ["Desarrollo de APIs con Python"]

    def test_keeps_the_candidates_own_skill_even_when_it_is_long(self):
        # Es dato del usuario, no invención del modelo.
        kept, dropped = sanitize_skills(
            ["Experiencia en gestión de proyectos y equipos"],
            source_skills=["Experiencia en gestión de proyectos y equipos"],
        )
        assert kept == ["Experiencia en gestión de proyectos y equipos"]
        assert dropped == []

    def test_deduplicates_case_insensitively(self):
        kept, _ = sanitize_skills(["Python", "python", "PYTHON"])
        assert kept == ["Python"]

    def test_ignores_non_strings(self):
        kept, dropped = sanitize_skills(["Python", None, 7])
        assert kept == ["Python"]
        assert len(dropped) == 2

    def test_a_missing_source_keeps_the_format_rule(self):
        kept, dropped = sanitize_skills(
            ["Python", "Desarrollo de APIs REST con FastAPI"]
        )
        assert kept == ["Python"]
        assert dropped == ["Desarrollo de APIs REST con FastAPI"]

    def test_a_non_list_is_empty(self):
        assert sanitize_skills(None) == ([], [])
        assert sanitize_skills("Python") == ([], [])


class TestGuardedSkills:
    """The list that is actually rendered."""

    def test_a_clean_list_is_kept_as_the_model_returned_it(self):
        # El modelo puede reducir la lista a lo que pide la vacante.
        rendered, dropped = guarded_skills(["Python", "SQL"], ["Python", "SQL", "AWS"])
        assert rendered == ["Python", "SQL"]
        assert dropped == []

    def test_a_list_that_is_not_a_list_of_skills_falls_back_to_the_source(self):
        rendered, dropped = guarded_skills(
            ["Desarrollo de APIs REST con Python", "Python"],
            ["Python", "FastAPI", "PostgreSQL"],
        )
        # No se queda con el superviviente: la lista del modelo no es
        # confiable, y las habilidades del candidato son el piso honesto.
        assert rendered == ["Python", "FastAPI", "PostgreSQL"]
        assert dropped == ["Desarrollo de APIs REST con Python"]

    def test_without_a_source_list_the_format_rule_still_applies(self):
        rendered, dropped = guarded_skills(
            ["Python", "Desarrollo de APIs REST con FastAPI"], []
        )
        assert rendered == ["Python"]
        assert dropped == ["Desarrollo de APIs REST con FastAPI"]

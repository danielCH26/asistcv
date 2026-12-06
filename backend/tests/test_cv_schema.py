"""
Tests for the structured CV schema (the editor round-trip).

The editor sends the whole structured payload back to the API and the
endpoint persists ``request.structured.model_dump()``. Pydantic ignores
unknown fields by default, so every key the schema did not declare was
silently dropped on save: the GitHub link and the professional profile
never reached the database and the exported CV had no contact links.
"""

from app.schemas.cv import CVStructuredData


class TestCVStructuredData:
    """The payload the editor sends and the API stores."""

    def test_keeps_links_and_summary(self) -> None:
        """Los enlaces y el perfil profesional sobreviven al guardado."""
        payload = CVStructuredData(
            full_name="Ana Torres",
            summary="Backend engineer with six years of experience.",
            links=[{"label": "GitHub", "url": "https://github.com/danielCH26"}],
        )

        dumped = payload.model_dump()

        assert dumped["summary"] == "Backend engineer with six years of experience."
        assert dumped["links"] == [
            {"label": "GitHub", "url": "https://github.com/danielCH26"}
        ]

    def test_keeps_keys_the_schema_does_not_declare(self) -> None:
        """Lo que el schema no conoce no se pierde al guardar."""
        payload = CVStructuredData(
            full_name="Ana Torres",
            projects=[{"title": "Pipeline de Prediccion"}],
        )

        dumped = payload.model_dump()

        assert dumped["projects"] == [{"title": "Pipeline de Prediccion"}]

    def test_defaults_stay_empty_lists(self) -> None:
        """Un CV sin datos opcionales guarda las listas vacías."""
        dumped = CVStructuredData(full_name="Ana Torres").model_dump()

        assert dumped["links"] == []
        assert dumped["languages"] == []
        assert dumped["summary"] is None

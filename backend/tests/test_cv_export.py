"""
Tests for the CV export (PDF / Word) service and its endpoints.

Covers:
- The document model built from a structured CV (loose shapes included).
- The two renderers produce real files (%PDF / OOXML zip magic).
- Filenames are slugged and ASCII-safe.
- The endpoints: content type, content-disposition, format validation
  (422), ownership (404 for someone else's CV), and the "not ready"
  state of an adaptation that has not completed yet.
"""

import io
import pathlib
from contextlib import asynccontextmanager

import pytest

from app.api.deps import CurrentUser, get_current_user
from app.db.models import CVAdaptation, User, UserCV

STRUCTURED = {
    "full_name": "Ana Torres",
    "email": "ana.torres@example.com",
    "phone": "+57 300 123 4567",
    "location": "Bogota, Colombia",
    "experience": [
        {
            "title": "Senior Backend Engineer",
            "company": "Nubank",
            "dates": "2021 - presente",
            "description": "- Leading a team of 6 engineers\n- Reduced p95 latency 38%",
        }
    ],
    "education": [{"degree": "Ingenieria de Software", "institution": "UNAL", "year": "2019"}],
    "skills": ["Python", "FastAPI", "PostgreSQL"],
    "languages": [{"name": "Espanol", "level": "nativo"}],
}


class TestBuildDocument:
    """The format-agnostic document model."""

    def test_links_land_in_the_contact_line(self):
        """Los enlaces (GitHub, portafolio) viajan en la línea de contacto."""
        from app.services.cv_export import build_document

        payload = dict(
            STRUCTURED,
            links=[
                {"label": "GitHub", "url": "https://github.com/danielCH26"},
                {"url": "https://daniel.dev"},
            ],
        )
        doc = build_document(payload)

        assert doc.contact == [
            "Bogota, Colombia",
            "ana.torres@example.com",
            "+57 300 123 4567",
            "GitHub: https://github.com/danielCH26",
            "https://daniel.dev",
        ]

    def test_programs_render_as_a_projects_section(self):
        """Los proyectos movidos a programs salen como seccion PROYECTOS,
        con el mismo layout de experiencia (company - title, fechas)."""
        from app.services.cv_export import (
            HEADING_EXPERIENCE,
            HEADING_PROJECTS,
            build_document,
        )

        payload = dict(
            STRUCTURED,
            programs=[
                {
                    "title": "Pipeline de Prediccion",
                    "company": "Santander Dataset",
                    "dates": "",
                    "description": "Pipeline automatizado de Machine Learning con PyTorch",
                }
            ],
        )
        doc = build_document(payload)

        kinds = [kind for kind, _heading, _entries in doc.sections]
        # Harvard order: la experiencia antes de los proyectos.
        assert kinds.index("experience") < kinds.index("projects")
        projects = next(
            entries for kind, _heading, entries in doc.sections if kind == "projects"
        )
        assert projects[0].title == "Pipeline de Prediccion"
        assert projects[0].company == "Santander Dataset"
        assert projects[0].bullets == [
            "Pipeline automatizado de Machine Learning con PyTorch"
        ]
        assert HEADING_PROJECTS
        assert HEADING_EXPERIENCE

    def test_projects_are_not_rendered_twice(self):
        """La sección PROYECTOS es la única que dibuja ``programs``.

        Regresión: el exportador tenía dos secciones alimentadas por la
        misma lista (``PROYECTOS`` y ``PROGRAMAS``), así que el CV salía
        con el portfolio duplicado.
        """
        from app.services.cv_export import build_document

        payload = dict(
            STRUCTURED,
            programs=[
                {
                    "title": "Pipeline de Prediccion",
                    "company": "Santander Dataset",
                    "dates": "",
                    "description": "Pipeline automatizado de Machine Learning con PyTorch",
                }
            ],
        )
        doc = build_document(payload)

        kinds = [kind for kind, _heading, _entries in doc.sections]
        assert kinds.count("projects") == 1
        assert "programs" not in kinds
        headings = [heading for _kind, heading, _entries in doc.sections]
        assert headings.count("PROYECTOS") == 1
        assert "PROGRAMAS" not in headings

    def test_builds_sections_from_a_full_payload(self):
        from app.services.cv_export import (
            HEADING_EDUCATION,
            HEADING_EXPERIENCE,
            HEADING_LANGUAGES,
            HEADING_SKILLS,
            build_document,
        )

        doc = build_document(STRUCTURED)

        assert doc.name == "Ana Torres"
        assert doc.contact == [
            "Bogota, Colombia",
            "ana.torres@example.com",
            "+57 300 123 4567",
        ]
        headings = [heading for _kind, heading, _entries in doc.sections]
        assert headings == [
            HEADING_EDUCATION,
            HEADING_EXPERIENCE,
            HEADING_SKILLS,
            HEADING_LANGUAGES,
        ]

    def test_experience_description_becomes_bullets(self):
        from app.services.cv_export import build_document

        doc = build_document(STRUCTURED)
        experience = next(
            entries for kind, _heading, entries in doc.sections if kind == "experience"
        )[0]

        assert experience.title == "Senior Backend Engineer"
        assert experience.company == "Nubank"
        assert experience.dates == "2021 - presente"
        assert experience.bullets == [
            "Leading a team of 6 engineers",
            "Reduced p95 latency 38%",
        ]

    def test_education_keeps_degree_institution_and_dates_apart(self):
        from app.services.cv_export import build_document

        doc = build_document(STRUCTURED)
        education = next(
            entries for kind, _heading, entries in doc.sections if kind == "education"
        )[0]

        assert education.title == "Ingenieria de Software"
        assert education.subtitle == "UNAL"
        assert education.dates == "2019"

    def test_skills_render_as_one_pipe_separated_line(self):
        from app.services.cv_export import build_document

        doc = build_document(STRUCTURED)
        skills = next(
            entries for kind, _heading, entries in doc.sections if kind == "skills"
        )[0]

        assert skills.title == "Python | FastAPI | PostgreSQL"

    def test_tolerates_sparse_and_empty_payloads(self):
        from app.services.cv_export import build_document

        assert build_document(None).sections == []
        assert build_document({}).name == ""
        doc = build_document({"full_name": "Solo Nombre"})
        assert doc.name == "Solo Nombre"
        assert doc.sections == []

    def test_education_without_recognised_keys_keeps_the_data(self):
        from app.services.cv_export import build_document

        doc = build_document({"education": [{"campus": "Universidad de los Andes"}]})
        entry = next(
            entries for kind, _heading, entries in doc.sections if kind == "education"
        )[0]
        assert entry.details == ["campus: Universidad de los Andes"]


class TestRenderers:
    """PDF and DOCX rendering."""

    def test_pdf_starts_with_the_pdf_magic(self):
        from app.services.cv_export import render

        content = render(STRUCTURED, "pdf")
        assert content.startswith(b"%PDF")
        assert len(content) > 1000

    def test_pdf_contains_the_candidate_text(self, tmp_path):
        from pdfminer.high_level import extract_text

        from app.services.cv_export import render

        path = tmp_path / "cv.pdf"
        path.write_bytes(render(STRUCTURED, "pdf"))

        extracted = extract_text(str(path))
        assert "ANA TORRES" in extracted
        assert "Nubank" in extracted
        assert "Python" in extracted

    def test_docx_is_a_valid_ooxml_zip(self):
        import io

        from docx import Document

        from app.services.cv_export import render

        content = render(STRUCTURED, "docx")
        assert content.startswith(b"PK")

        document = Document(io.BytesIO(content))
        texts = [p.text for p in document.paragraphs]
        assert any("ANA TORRES" in t for t in texts)
        assert any("Nubank" in t for t in texts)
        assert any("Python" in t for t in texts)

    def test_both_formats_carry_the_same_content(self, tmp_path):
        from docx import Document
        from pdfminer.high_level import extract_text

        from app.services.cv_export import render

        pdf_path = tmp_path / "cv.pdf"
        pdf_path.write_bytes(render(STRUCTURED, "pdf"))
        pdf_text = extract_text(str(pdf_path))

        docx_path = tmp_path / "cv.docx"
        docx_path.write_bytes(render(STRUCTURED, "docx"))
        docx_text = "\n".join(p.text for p in Document(str(docx_path)).paragraphs)

        for token in ("ANA TORRES", "Nubank", "FastAPI"):
            assert token in pdf_text
            assert token in docx_text

    def test_empty_cv_renders_without_raising(self):
        from app.services.cv_export import render

        assert render({}, "pdf").startswith(b"%PDF")
        assert render({}, "docx").startswith(b"PK")

    def test_unsupported_format_raises(self):
        from app.services.cv_export import render

        with pytest.raises(ValueError):
            render(STRUCTURED, "txt")


class TestHarvardLayout:
    """The visual layout the CV must follow (and the ATS constraints)."""

    def _pdf_text(self, payload: dict) -> str:
        import tempfile

        from pypdf import PdfReader

        from app.services.cv_export import render

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as handle:
            handle.write(render(payload, "pdf"))
            path = handle.name
        try:
            return PdfReader(path).pages[0].extract_text()
        finally:
            pathlib.Path(path).unlink(missing_ok=True)

    def test_name_is_centered_in_caps(self, tmp_path):
        from pypdf import PdfReader

        from app.services.cv_export import render

        path = tmp_path / "cv.pdf"
        path.write_bytes(render(STRUCTURED, "pdf"))
        text = PdfReader(str(path)).pages[0].extract_text()

        assert "ANA TORRES" in text
        assert "Ana Torres" not in text.replace("ANA TORRES", "")

    def test_section_headings_are_present_and_in_harvard_order(self):
        text = self._pdf_text(STRUCTURED)

        assert "EDUCACIÓN" in text
        assert "EXPERIENCIA PROFESIONAL" in text
        assert "HABILIDADES" in text
        assert "IDIOMAS" in text
        assert text.index("EDUCACIÓN") < text.index("EXPERIENCIA PROFESIONAL")
        assert text.index("EXPERIENCIA PROFESIONAL") < text.index("HABILIDADES")

    def test_entries_show_company_role_and_dates(self):
        text = self._pdf_text(STRUCTURED)

        assert "Nubank" in text
        assert "Senior Backend Engineer" in text
        assert "2021 - presente" in text

    def test_bullets_are_present(self):
        text = self._pdf_text(STRUCTURED)

        assert "Leading a team of 6 engineers" in text
        assert "Reduced p95 latency 38%" in text

    def test_contact_line_is_present(self):
        text = self._pdf_text(STRUCTURED)

        assert "ana.torres@example.com" in text
        assert "Bogota, Colombia" in text

    def test_no_table_structure_in_the_pdf(self):
        """ATS parsers read tables badly: the PDF must not contain one."""

        from app.services.cv_export import render

        pdf = render(STRUCTURED, "pdf")
        # reportlab writes a table as "/Tbl" in the content stream.
        assert b"/Tbl" not in pdf

    def test_docx_has_the_same_headings(self, tmp_path):
        from docx import Document

        from app.services.cv_export import render

        path = tmp_path / "cv.docx"
        path.write_bytes(render(STRUCTURED, "docx"))
        texts = [p.text for p in Document(str(path)).paragraphs]

        assert "ANA TORRES" in texts
        assert "EXPERIENCIA PROFESIONAL" in texts
        assert "EDUCACIÓN" in texts
        assert "HABILIDADES" in texts

    def test_docx_keeps_the_bullets_as_bullets(self, tmp_path):
        from docx import Document

        from app.services.cv_export import render

        path = tmp_path / "cv.docx"
        path.write_bytes(render(STRUCTURED, "docx"))
        bullets = [
            p.text for p in Document(str(path)).paragraphs if p.style.name == "List Bullet"
        ]

        assert "Leading a team of 6 engineers" in bullets
        assert "Reduced p95 latency 38%" in bullets

    def test_languages_are_a_bulleted_list(self, tmp_path):
        """The Harvard template lists the languages as bullets."""
        from docx import Document

        from app.services.cv_export import render

        payload = {**STRUCTURED, "languages": [{"name": "Espanol", "level": "nativo"}]}
        path = tmp_path / "cv.docx"
        path.write_bytes(render(payload, "docx"))
        bullets = [
            p.text for p in Document(str(path)).paragraphs if p.style.name == "List Bullet"
        ]

        assert "Espanol: nativo" in bullets

    def test_education_institution_is_in_italics(self, tmp_path):
        """The institution goes under the degree, in italics."""
        from docx import Document

        from app.services.cv_export import render

        path = tmp_path / "cv.docx"
        path.write_bytes(render(STRUCTURED, "docx"))
        institution = [
            paragraph
            for paragraph in Document(str(path)).paragraphs
            if paragraph.text.strip() == "UNAL"
        ]

        assert institution, "the institution should be rendered"
        assert any(run.italic for run in institution[0].runs)

    def test_docx_dates_tab_stop_is_inside_the_text_column(self, tmp_path):
        """Regression: the right tab stop was OUTSIDE the text area.

        The default python-docx template is Letter with 3.175 cm margins
        (15.24 cm of text) while the tab stop sat at 17 cm, so Word pushed
        the dates onto the next line instead of aligning them right.
        """
        from docx import Document

        from app.services.cv_export import render

        path = tmp_path / "cv.docx"
        path.write_bytes(render(STRUCTURED, "docx"))
        document = Document(str(path))
        section = document.sections[0]
        text_width = section.page_width - section.left_margin - section.right_margin

        stops = [
            stop
            for paragraph in document.paragraphs
            for stop in paragraph.paragraph_format.tab_stops
        ]

        assert stops, "the headline must carry a right tab stop"
        for stop in stops:
            assert stop.position <= text_width, (
                f"the tab stop ({stop.position.cm:.2f} cm) is outside the "
                f"text column ({text_width.cm:.2f} cm)"
            )

    def test_unsupported_characters_do_not_corrupt_the_pdf(self):
        """Cyrillic / emoji must not turn into garbage glyphs."""
        payload = {
            "full_name": "Иван",
            "experience": [
                {"title": "Dev", "company": "X", "dates": "2024", "description": "Привет"}
            ],
            "skills": ["Python"],
        }
        text = self._pdf_text(payload)

        # The document is still readable and the Latin parts survive.
        assert "Dev" in text
        assert "X" in text
        assert "Python" in text
        # No broken glyphs in the extracted text (ATS reads this text).
        assert "\x7f" not in text
        assert "(cid:" not in text

    def test_bullets_leave_no_marker_character_in_the_text(self):
        """The bullet is a drawn circle: the text carries only the words."""
        text = self._pdf_text(STRUCTURED)

        assert "Leading a team of 6 engineers" in text
        assert "(cid:" not in text
        assert "\x7f" not in text

    def test_dates_are_drawn_inside_the_page(self):
        """Regression: the dates were drawn OUTSIDE the left margin.

        ``HeaderLine.wrap`` must publish the width it was given. When it
        did not, ``drawRightString`` used ``x=0`` and the dates were
        rendered to the left of the margin, on top of the headline.
        """
        import re

        from pypdf import PdfReader

        from app.services.cv_export import render

        pdf = render(STRUCTURED, "pdf")
        reader = PdfReader(io.BytesIO(pdf))
        stream = reader.pages[0].get_contents().get_data().decode("latin-1")

        # Every text run starts with "a b c d x y Tm"; x is relative to
        # the text column, so a negative value means "off the left margin".
        xs = [
            float(match.group(5))
            for match in re.finditer(
                r"([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+Tm",
                stream,
            )
        ]

        assert xs, "the PDF should contain positioned text"
        assert min(xs) >= 0, f"text drawn off the left margin: x={min(xs)}"

    def test_dates_are_aligned_to_the_right_margin(self):
        """The dates sit at the right edge of the text column."""
        import re

        from pypdf import PdfReader

        from app.services.cv_export import render

        pdf = render(STRUCTURED, "pdf")
        reader = PdfReader(io.BytesIO(pdf))
        stream = reader.pages[0].get_contents().get_data().decode("latin-1")

        xs = [
            float(match.group(5))
            for match in re.finditer(
                r"([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+Tm",
                stream,
            )
        ]

        # A4 minus the 20mm margins is the text column. The dates must
        # start in its right half — not at the left edge.
        assert max(xs) > 200, f"the dates are not right-aligned: max x={max(xs)}"


class TestFilenames:
    """Download file names."""

    def test_slugify_strips_accents_and_punctuation(self):
        from app.services.cv_export import slugify_name

        assert slugify_name("Ana Torres") == "ana-torres"
        assert slugify_name("José Núñez-López") == "jose-nunez-lopez"
        assert slugify_name("   ") == "cv"
        assert slugify_name("") == "cv"

    def test_build_filename_uses_the_right_extension(self):
        from app.services.cv_export import build_filename

        assert build_filename("Ana Torres", "pdf") == "cv-ana-torres.pdf"
        assert build_filename("Ana Torres", "docx") == "cv-ana-torres.docx"
        assert (
            build_filename("Ana Torres", "pdf", suffix="adaptado")
            == "cv-ana-torres-adaptado.pdf"
        )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


def _make_current_user(user: User) -> CurrentUser:
    return CurrentUser(
        id=user.id, name=user.full_name, role=user.role, auth_method="jwt"
    )


async def _create_user(clean_db, email: str) -> User:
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
        return user


async def _create_cv(clean_db, owner_user_id: int) -> UserCV:
    async with clean_db.session_factory() as session:
        cv = UserCV(
            owner_user_id=owner_user_id,
            original_filename="cv.pdf",
            structured=STRUCTURED,
            content_version=1,
        )
        session.add(cv)
        await session.commit()
        await session.refresh(cv)
        return cv


@asynccontextmanager
async def _override_current_user(user: User):
    app = __import__("app.main", fromlist=["app"]).app
    current = _make_current_user(user)
    app.dependency_overrides[get_current_user] = lambda: current
    try:
        yield current
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@asynccontextmanager
async def _enable_adaptation_flag():
    """Flip ADAPTATION_ENABLED for the routes under the adaptations router.

    The export route lives on that router, so it inherits the kill-switch:
    with the flag off the whole router answers 503 FEATURE_DISABLED.
    """
    from app.core.config import get_settings

    settings = get_settings()
    original = settings.adaptation_enabled
    settings.adaptation_enabled = True
    try:
        yield
    finally:
        settings.adaptation_enabled = original


class TestCVExportEndpoint:
    """GET /v1/cvs/{id}/export."""

    @pytest.mark.asyncio
    async def test_export_requires_auth(self, async_client, clean_db):
        user = await _create_user(clean_db, "noauth@example.com")
        cv = await _create_cv(clean_db, user.id)

        response = await async_client.get(f"/v1/cvs/{cv.id}/export?format=pdf")

        assert response.status_code in (401, 403)

    @pytest.mark.asyncio
    async def test_export_pdf_returns_a_pdf_attachment(
        self, async_client, clean_db, override_get_session
    ):
        user = await _create_user(clean_db, "owner@example.com")
        cv = await _create_cv(clean_db, user.id)

        async with _override_current_user(user):
            response = await async_client.get(f"/v1/cvs/{cv.id}/export?format=pdf")

        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        assert "attachment" in response.headers["content-disposition"]
        assert "cv-ana-torres.pdf" in response.headers["content-disposition"]
        assert response.content.startswith(b"%PDF")

    @pytest.mark.asyncio
    async def test_export_docx_returns_a_word_attachment(
        self, async_client, clean_db, override_get_session
    ):
        user = await _create_user(clean_db, "owner2@example.com")
        cv = await _create_cv(clean_db, user.id)

        async with _override_current_user(user):
            response = await async_client.get(f"/v1/cvs/{cv.id}/export?format=docx")

        assert response.status_code == 200
        assert "wordprocessingml.document" in response.headers["content-type"]
        assert "cv-ana-torres.docx" in response.headers["content-disposition"]
        assert response.content.startswith(b"PK")

    @pytest.mark.asyncio
    async def test_export_defaults_to_pdf(
        self, async_client, clean_db, override_get_session
    ):
        user = await _create_user(clean_db, "owner3@example.com")
        cv = await _create_cv(clean_db, user.id)

        async with _override_current_user(user):
            response = await async_client.get(f"/v1/cvs/{cv.id}/export")

        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"

    @pytest.mark.asyncio
    async def test_export_rejects_unknown_format(
        self, async_client, clean_db, override_get_session
    ):
        user = await _create_user(clean_db, "owner4@example.com")
        cv = await _create_cv(clean_db, user.id)

        async with _override_current_user(user):
            response = await async_client.get(f"/v1/cvs/{cv.id}/export?format=txt")

        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_export_of_another_users_cv_is_404(
        self, async_client, clean_db, override_get_session
    ):
        owner = await _create_user(clean_db, "owner5@example.com")
        other = await _create_user(clean_db, "other5@example.com")
        cv = await _create_cv(clean_db, owner.id)

        async with _override_current_user(other):
            response = await async_client.get(f"/v1/cvs/{cv.id}/export?format=pdf")

        assert response.status_code == 404
        assert response.json()["detail"] == "CV_NOT_FOUND"


class TestAdaptationExportEndpoint:
    """GET /v1/adaptations/{id}/export."""

    @asynccontextmanager
    async def _adaptation(
        self, clean_db, owner_user_id: int, status: str
    ) -> CVAdaptation:
        async with clean_db.session_factory() as session:
            row = CVAdaptation(
                parent_cv_id=None,
                owner_user_id=owner_user_id,
                jd_text_hash="hash",
                adapted_cv_json=STRUCTURED if status == "completed" else {},
                content_version=1,
                status=status,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            yield row

    @pytest.mark.asyncio
    async def test_export_completed_adaptation(
        self, async_client, clean_db, override_get_session
    ):
        user = await _create_user(clean_db, "adaptowner@example.com")

        async with self._adaptation(clean_db, user.id, "completed") as row:
            async with _override_current_user(user), _enable_adaptation_flag():
                response = await async_client.get(
                    f"/v1/adaptations/{row.id}/export?format=pdf"
                )

            assert response.status_code == 200
            assert response.headers["content-type"] == "application/pdf"
            assert "cv-ana-torres-adaptado.pdf" in response.headers["content-disposition"]
            assert response.content.startswith(b"%PDF")

    @pytest.mark.asyncio
    async def test_export_merges_the_source_identity_into_old_rows(
        self, async_client, clean_db, override_get_session
    ):
        """Filas adaptadas antes de la fusión exportan un documento completo.

        El JSON de la fila es la forma vieja del contrato ``AdaptedCV``:
        sin contacto, sin resumen y con skills vacías. El endpoint los
        toma del CV fuente, así que el documento Harvard sale con su
        bloque de encabezado (nombre, contacto, PERFIL PROFESIONAL) y la
        sección HABILIDADES.
        """
        import io

        from pypdf import PdfReader

        user = await _create_user(clean_db, "adaptmerge@example.com")
        source_structured = {
            **STRUCTURED,
            "summary": "Ingeniera backend con enfoque en fiabilidad.",
        }

        async with clean_db.session_factory() as session:
            cv = UserCV(
                owner_user_id=user.id,
                original_filename="cv.pdf",
                structured=source_structured,
                content_version=1,
            )
            session.add(cv)
            await session.commit()
            await session.refresh(cv)

            row = CVAdaptation(
                parent_cv_id=cv.id,
                owner_user_id=user.id,
                jd_text_hash="hash",
                adapted_cv_json={
                    "full_name": "Ana Torres",
                    "experience": [],
                    "skills": [],
                    "education": [],
                    "languages": [],
                },
                content_version=1,
                status="completed",
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            row_id = row.id

        async with _override_current_user(user), _enable_adaptation_flag():
            response = await async_client.get(
                f"/v1/adaptations/{row_id}/export?format=pdf"
            )

        assert response.status_code == 200
        assert response.content.startswith(b"%PDF")
        text = "\n".join(
            page.extract_text()
            for page in PdfReader(io.BytesIO(response.content)).pages
        )
        # La línea de contacto y el resumen vienen del CV fuente.
        assert "ana.torres@example.com" in text
        assert "PERFIL PROFESIONAL" in text
        assert "Ingeniera backend" in text
        # Las skills vacías de la fila caen al fallback del fuente.
        assert "Python | FastAPI | PostgreSQL" in text

    @pytest.mark.asyncio
    async def test_export_drops_the_skills_that_are_phrases(
        self, async_client, clean_db, override_get_session
    ):
        """Las filas con HABILIDADES lleno de frases exportan las skills del CV.

        Es el caso que reportó el usuario: el modelo metía frases en
        "skills" ("Desarrollo de APIs REST con Python") y la sección
        HABILIDADES salía con un muro de texto en vez de una lista de
        tecnologías. La exportación aplica el guard de formato, así que
        el documento sale con las habilidades reales del candidato.
        """
        from pypdf import PdfReader

        user = await _create_user(clean_db, "adaptskills@example.com")

        async with clean_db.session_factory() as session:
            cv = UserCV(
                owner_user_id=user.id,
                original_filename="cv.pdf",
                structured={**STRUCTURED},
                content_version=1,
            )
            session.add(cv)
            await session.commit()
            await session.refresh(cv)

            row = CVAdaptation(
                parent_cv_id=cv.id,
                owner_user_id=user.id,
                jd_text_hash="hash",
                adapted_cv_json={
                    "full_name": "Ana Torres",
                    "experience": [],
                    "skills": [
                        "Desarrollo de APIs REST con Python",
                        "Construccion de pipelines de datos en AWS",
                    ],
                    "education": [],
                    "languages": [],
                },
                content_version=1,
                status="completed",
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            row_id = row.id

        async with _override_current_user(user), _enable_adaptation_flag():
            response = await async_client.get(
                f"/v1/adaptations/{row_id}/export?format=pdf"
            )

        assert response.status_code == 200
        text = "\n".join(
            page.extract_text()
            for page in PdfReader(io.BytesIO(response.content)).pages
        )
        assert "Desarrollo de APIs REST" not in text
        assert "Construccion de pipelines" not in text
        # Las habilidades del CV fuente salen en su lugar.
        assert "Python | FastAPI | PostgreSQL" in text

    @pytest.mark.asyncio
    async def test_export_repairs_a_description_collapsed_into_labels(
        self, async_client, clean_db, override_get_session
    ):
        """Las filas con los bullets reducidos a dos palabras se reparan.

        Es el segundo síntoma que reportó el usuario: el modelo devolvía
        "Backend engineering" en vez de los bullets del CV. Al exportar
        se comparan con el CV fuente y, cuando el modelo recortó el
        contenido, el documento sale con las palabras del candidato.
        """
        from pypdf import PdfReader

        user = await _create_user(clean_db, "adaptcollapse@example.com")

        async with clean_db.session_factory() as session:
            cv = UserCV(
                owner_user_id=user.id,
                original_filename="cv.pdf",
                structured={**STRUCTURED},
                content_version=1,
            )
            session.add(cv)
            await session.commit()
            await session.refresh(cv)

            row = CVAdaptation(
                parent_cv_id=cv.id,
                owner_user_id=user.id,
                jd_text_hash="hash",
                adapted_cv_json={
                    "full_name": "Ana Torres",
                    "experience": [
                        {
                            "title": "Senior Backend Engineer",
                            "company": "Nubank",
                            "dates": "2021 - presente",
                            "description": "Backend engineering",
                        }
                    ],
                    "skills": ["Python"],
                    "education": [],
                    "languages": [],
                },
                content_version=1,
                status="completed",
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            row_id = row.id

        async with _override_current_user(user), _enable_adaptation_flag():
            response = await async_client.get(
                f"/v1/adaptations/{row_id}/export?format=pdf"
            )

        assert response.status_code == 200
        text = "\n".join(
            page.extract_text()
            for page in PdfReader(io.BytesIO(response.content)).pages
        )
        assert "Backend engineering" not in text
        # Los bullets originales del CV salen en su lugar.
        assert "Leading a team of 6 engineers" in text
        assert "Reduced p95 latency 38%" in text

    @pytest.mark.asyncio
    async def test_export_pending_adaptation_is_409(
        self, async_client, clean_db, override_get_session
    ):
        user = await _create_user(clean_db, "adaptpending@example.com")

        async with self._adaptation(clean_db, user.id, "pending") as row:
            async with _override_current_user(user), _enable_adaptation_flag():
                response = await async_client.get(
                    f"/v1/adaptations/{row.id}/export?format=pdf"
                )

            assert response.status_code == 409
            assert response.json()["detail"] == "ADAPTATION_NOT_READY"

    @pytest.mark.asyncio
    async def test_export_of_another_users_adaptation_is_404(
        self, async_client, clean_db, override_get_session
    ):
        owner = await _create_user(clean_db, "adaptowner2@example.com")
        other = await _create_user(clean_db, "adaptother2@example.com")

        async with self._adaptation(clean_db, owner.id, "completed") as row:
            async with _override_current_user(other), _enable_adaptation_flag():
                response = await async_client.get(
                    f"/v1/adaptations/{row.id}/export?format=pdf"
                )

            assert response.status_code == 404

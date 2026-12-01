"""
Tests for the section-aware CV extractor (``app.services.cv_extractor``).

The extractor is what turns a CV's raw text into the structured payload
the product works with. The cases below pin the behaviour the rest of
the product depends on:

- the experience entries carry title / company / dates / bullets (they
  used to be placeholders like "Experience from 2021 to 2025"),
- the description of an entry is the joined bullet text (the honesty
  validator compares against it),
- CVs WITHOUT section headings still produce a usable payload (the
  keyword fallback).
"""

from app.services import cv_extractor, pdf_parser

CV_ES = """Ana Torres
ana.torres@example.com | +57 300 123 4567 | Bogota, Colombia

EXPERIENCIA
Senior Backend Engineer, Nubank (2021 - presente)
- Liderando un equipo de 6 ingenieros
- Reduciendo la latencia p95 un 38% con Postgres y Redis

Backend Developer, Platzi (2019 - 2021)
- APIs REST con FastAPI y PostgreSQL
- Tests automatizados con pytest

EDUCACION
Ingenieria de Software, Universidad Nacional (2015 - 2019)

SKILLS
Python, FastAPI, PostgreSQL, Docker, AWS, GitHub Actions

IDIOMAS
Espanol (nativo), Ingles (intermedio)
"""

CV_EN = """John Doe
john@example.com | +1 555 123 4567 | New York

WORK EXPERIENCE
Staff Engineer | Acme Corp (2020 - 2024)
• Owned the platform roadmap
• Cut deploy time from 40 minutes to 6

EDUCATION
BSc Computer Science, MIT (2012 - 2016)

TECHNICAL SKILLS
Python, Kubernetes, Terraform

LANGUAGES
English (native), Spanish (fluent)
"""


class TestSectionDetection:
    """Finding the sections of a CV."""

    def test_detects_spanish_sections(self):
        sections, _ = cv_extractor.split_sections(CV_ES)
        assert set(sections) == {"experience", "education", "skills", "languages"}

    def test_detects_english_sections(self):
        sections, _ = cv_extractor.split_sections(CV_EN)
        assert set(sections) == {"experience", "education", "skills", "languages"}

    def test_preamble_holds_the_contact_block(self):
        _sections, preamble = cv_extractor.split_sections(CV_ES)
        assert preamble[0] == "Ana Torres"

    def test_heading_with_a_year_range_is_a_heading(self):
        assert cv_extractor._match_heading("EXPERIENCIA (2020 - 2025)") == "experience"

    def test_numbered_heading_is_a_heading(self):
        assert cv_extractor._match_heading("02 · Experiencia") == "experience"

    def test_inline_heading_with_content(self):
        sections, _ = cv_extractor.split_sections("SKILLS: Python, SQL\nEDUCACION")
        assert sections["skills"] == ["Python, SQL"]


class TestExperienceParsing:
    """The entries of the experience section."""

    def test_parses_title_company_dates_and_bullets(self):
        sections, _ = cv_extractor.split_sections(CV_ES)
        entries = cv_extractor.parse_entries(sections["experience"])

        assert len(entries) == 2
        first = entries[0]
        assert first["title"] == "Senior Backend Engineer"
        assert first["company"] == "Nubank"
        assert first["dates"] == "2021 - presente"
        assert first["description"] == [
            "Liderando un equipo de 6 ingenieros",
            "Reduciendo la latencia p95 un 38% con Postgres y Redis",
        ]

    def test_parses_pipe_separated_english_entry(self):
        sections, _ = cv_extractor.split_sections(CV_EN)
        entries = cv_extractor.parse_entries(sections["experience"])

        assert entries[0]["title"] == "Staff Engineer"
        assert entries[0]["company"] == "Acme Corp"
        assert entries[0]["dates"] == "2020 - 2024"

    def test_title_on_its_own_line_before_the_dates(self):
        entries = cv_extractor.parse_entries(
            ["Senior Backend Engineer", "Nubank | 2021 - 2023", "- Did things"]
        )
        assert entries[0]["title"] == "Senior Backend Engineer"
        assert entries[0]["company"] == "Nubank"
        assert entries[0]["dates"] == "2021 - 2023"

    def test_bullets_without_marker_belong_to_the_entry(self):
        entries = cv_extractor.parse_entries(
            ["Developer, Acme (2020 - 2021)", "Built and shipped the billing service"]
        )
        assert entries[0]["description"] == ["Built and shipped the billing service"]

    def test_entry_without_bullets_has_an_empty_description(self):
        entries = cv_extractor.parse_entries(["Consultant, Acme (2020 - 2021)"])
        assert entries[0]["description"] == []


class TestSimpleSections:
    """Skills, education and languages."""

    def test_skills_keep_the_users_wording(self):
        sections, _ = cv_extractor.split_sections(CV_ES)
        skills = cv_extractor.parse_skills(sections["skills"])

        assert "Python" in skills
        assert "FastAPI" in skills
        assert "GitHub Actions" in skills
        assert "PYTHON" not in skills  # no uppercase keyword noise

    def test_education_entries_carry_degree_institution_and_dates(self):
        sections, _ = cv_extractor.split_sections(CV_ES)
        education = cv_extractor.parse_entries(sections["education"])

        assert len(education) == 1
        assert education[0]["title"] == "Ingenieria de Software"
        assert education[0]["company"] == "Universidad Nacional"
        assert education[0]["dates"] == "2015 - 2019"

    def test_languages_drop_the_level(self):
        sections, _ = cv_extractor.split_sections(CV_ES)
        languages = cv_extractor.parse_languages(sections["languages"])

        assert languages == ["Espanol", "Ingles"]


class TestHeadingsWithQualifier:
    """Headings that carry a qualifier ("EXPERIENCIA EN AUTOMATIZACION").

    The CV that came out of the QA run wrote its headings that way, and
    the extractor missed every one of them: the CV reached the
    adaptation with no experience at all, and the honesty validator
    rejected every rewrite of it.
    """

    CV_QUALIFIED = """Daniel Cordoba
daniel@example.com

RESUMEN PROFESIONAL
Ingeniero de automatizacion e integraciones.

EXPERIENCIA EN AUTOMATIZACION
Analista de Datos & Automatizacion | Gobernacion del Archipelago
Enero 2026 - Presente
- Diseno pipelines ETL automatizados para datos administrativos

PROYECTOS DE AUTOMATIZACION
Pipeline de Prediccion | Santander Dataset
- Pipeline automatizado de Machine Learning para prediccion con PyTorch

EDUCACION
Ingenieria en Ciencia de Datos | Universidad Pontificia
2023 - 2026

HABILIDADES TECNICAS
IA & Machine Learning: GPT-4/OpenAI API, LLMs, PyTorch
"""

    def test_heading_with_qualifier_is_a_heading(self):
        assert cv_extractor._match_heading("EXPERIENCIA EN AUTOMATIZACIÓN") == "experience"
        assert cv_extractor._match_heading("HABILIDADES TÉCNICAS") == "skills"
        assert cv_extractor._match_heading("PROYECTOS DE AUTOMATIZACIÓN") == "projects"

    def test_qualified_headings_are_detected(self):
        sections, _ = cv_extractor.split_sections(self.CV_QUALIFIED)
        # "RESUMEN PROFESIONAL" es la sección de perfil; sus líneas son
        # el "about me" del CV y ya no se descartan con el preámbulo.
        assert set(sections) == {"profile", "experience", "projects", "education", "skills"}

    def test_a_sentence_starting_with_the_alias_is_not_a_heading(self):
        """A sentence is not a heading, however it starts."""
        assert cv_extractor._match_heading("Experiencia del usuario final") is None
        assert cv_extractor._match_heading("Habilidades del equipo para el proyecto") is None

    def test_dates_on_their_own_line_keep_the_title(self):
        sections, _ = cv_extractor.split_sections(self.CV_QUALIFIED)
        entries = cv_extractor.parse_entries(sections["experience"])

        assert len(entries) == 1
        assert entries[0]["title"] == "Analista de Datos & Automatizacion"
        assert entries[0]["company"] == "Gobernacion del Archipelago"
        assert entries[0]["dates"] == "Enero 2026 - Presente"
        assert "pipelines ETL" in entries[0]["description"][0]

    def test_projects_join_the_experience_list(self):
        result = pdf_parser._build_structured_cv(self.CV_QUALIFIED, "es")

        titles = [entry["title"] for entry in result["experience"]]
        assert "Analista de Datos & Automatizacion" in titles
        assert "Pipeline de Prediccion" in titles

    def test_skills_drop_the_category_label(self):
        """The category is a label; the technologies are the skills."""
        result = pdf_parser._build_structured_cv(self.CV_QUALIFIED, "es")

        assert "PyTorch" in result["skills"]
        assert "GPT-4/OpenAI API" in result["skills"]
        assert not any(skill.lower().startswith("ia & machine") for skill in result["skills"])


class TestProfileSection:
    """El perfil profesional ("Resumen", "Perfil", "About me").

    Esas líneas caían al preámbulo y se descartaban: el payload
    estructurado no tenía summary, así que el CV adaptado se exportaba
    sin la sección PERFIL PROFESIONAL que el usuario reportó faltante.
    """

    def test_profile_headings_are_recognised(self):
        assert cv_extractor._match_heading("RESUMEN PROFESIONAL") == "profile"
        assert cv_extractor._match_heading("Perfil Profesional") == "profile"
        assert cv_extractor._match_heading("PERFIL") == "profile"
        assert cv_extractor._match_heading("About Me") == "profile"
        assert cv_extractor._match_heading("OBJETIVO") == "profile"

    def test_profile_lines_become_the_summary(self):
        result = pdf_parser._build_structured_cv(
            TestHeadingsWithQualifier.CV_QUALIFIED, "es"
        )

        assert result["summary"] == "Ingeniero de automatizacion e integraciones."

    def test_a_cv_without_the_section_has_no_summary(self):
        result = pdf_parser._build_structured_cv(CV_ES, "es")

        assert result["summary"] is None

    def test_a_sentence_starting_with_perfil_is_not_a_heading(self):
        assert cv_extractor._match_heading("Perfil orientado a resultados") is None


class TestLooksLikePersonName:
    """Los rótulos del documento y los encabezados nunca son el nombre.

    El primer renglón de un PDF suele ser "CURRICULUM VITAE"; tomarlo
    como nombre hacía que el documento Harvard se titulárase con el
    rótulo y no con la persona.
    """

    def test_document_titles_are_rejected(self):
        assert not cv_extractor.looks_like_person_name("CURRICULUM VITAE")
        assert not cv_extractor.looks_like_person_name("Hoja de Vida")
        assert not cv_extractor.looks_like_person_name("CV")
        assert not cv_extractor.looks_like_person_name("Resume")

    def test_section_headings_are_rejected(self):
        assert not cv_extractor.looks_like_person_name("PERFIL PROFESIONAL")
        assert not cv_extractor.looks_like_person_name("EXPERIENCIA")

    def test_contact_lines_are_rejected(self):
        assert not cv_extractor.looks_like_person_name("juan@example.com")
        assert not cv_extractor.looks_like_person_name("linkedin.com/in/juan")

    def test_a_name_is_accepted(self):
        assert cv_extractor.looks_like_person_name("Juan Pablo Gomez")
        assert cv_extractor.looks_like_person_name("MARIA CAMILA RODRIGUEZ")


class TestBuildStructured:
    """The payload the rest of the product consumes."""

    def test_structure_from_a_real_cv(self):
        result = pdf_parser._build_structured_cv(CV_ES, "es")

        assert result["full_name"] == "Ana Torres"
        assert result["email"] == "ana.torres@example.com"
        assert result["experience"][0]["title"] == "Senior Backend Engineer"
        assert result["experience"][0]["company"] == "Nubank"
        assert "Liderando un equipo" in result["experience"][0]["description"]
        assert "Python" in result["skills"]
        assert result["education"][0]["title"] == "Ingenieria de Software"

    def test_description_is_a_string_not_a_list(self):
        result = pdf_parser._build_structured_cv(CV_ES, "es")
        assert isinstance(result["experience"][0]["description"], str)

    def test_cv_without_sections_falls_back_to_the_keyword_extraction(self):
        text = "John Doe\njohn@example.com\n555-123-4567\nSkills: Python, SQL"
        result = pdf_parser._build_structured_cv(text, "en")

        assert result["full_name"] == "John Doe"
        assert result["email"] == "john@example.com"
        assert result["phone"] == "555-123-4567"
        assert "SQL" in result["skills"]

    def test_cv_without_sections_keeps_the_legacy_experience_extraction(self):
        """A CV with no headings still yields the keyword-derived experience."""
        text = (
            "John Doe\njohn@example.com\n5 years of experience building APIs\n"
            "Worked from 2020 to 2024"
        )
        result = pdf_parser._build_structured_cv(text, "en")

        assert result["experience"]
        assert "years" in result["experience"][0]

    def test_empty_text_does_not_raise(self):
        result = pdf_parser._build_structured_cv("", "es")
        assert result["full_name"] == "Unknown"
        assert result["experience"] == []

    def test_experience_shape_matches_the_adaptation_contract(self):
        """The adaptation runner expects title/company/dates/description."""
        result = pdf_parser._build_structured_cv(CV_ES, "es")
        for entry in result["experience"]:
            assert set(entry) == {"title", "company", "dates", "description"}

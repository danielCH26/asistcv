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

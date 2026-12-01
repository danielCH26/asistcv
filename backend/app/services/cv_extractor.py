"""
Section-aware CV structuring.

Why this module exists
----------------------
``pdf_parser`` used to build the structured CV with keyword matching over
the whole text: it found the email, the phone and a bag of technologies,
but it could NOT tell that "Senior Backend Engineer, Nubank (2021 -
presente)" was a job. The experience entries it produced were
placeholders (``{"years": 4, "description": "Experience from 2021 to
2025"}``) and the education entry was ``{"level": "universidad",
"description": "Education with universidad"}``.

That placeholder text was not cosmetic. It became:

* the payload the adaptation rewrites (the LLM had no job title, no
  company and no bullets to work with), and
* the source blob the honesty validator compares against
  (``adaptation_validator._source_blob`` reads
  ``experience[*].description``).

A CV whose jobs have no titles is a CV the product cannot honestly
adapt, and a CV the exporter renders as an empty shell.

This module parses the CV the way a CV is actually written: by
SECTION. It finds the section headings, then parses the entries inside
each one:

    EXPERIENCIA
    Senior Backend Engineer, Nubank (2021 - presente)
    - Leading a team of 6 engineers
    - Reduced p95 latency 38%

becomes::

    {
        "title": "Senior Backend Engineer",
        "company": "Nubank",
        "dates": "2021 - presente",
        "description": "Leading a team of 6 engineers\\nReduced p95 latency 38%",
    }

Design constraints
------------------
* **Deterministic and free.** No LLM call: the upload path stays fast,
  cheap and cannot fail because of a provider.
* **Shape-compatible.** The output keeps the contract the rest of the
  product already expects — the same shape as
  ``app.llm.schemas.AdaptedCV`` (``experience[*]`` with title/company/
  dates/description, ``skills`` as a list of strings, ``education`` as a
  list of dicts, ``languages`` as a list of strings) plus the identity
  fields the CV carries at the top (``full_name``, ``email``, ``phone``,
  ``location``, ``summary``). The adaptation runner and the honesty
  validator keep working unchanged; the runner copies the identity
  fields into the adapted payload so the exported document keeps the
  header block of the Harvard layout.
* **Never worse than before.** When the text has no recognizable
  sections (a free-form CV, a scan with a broken layout), the caller
  falls back to the legacy keyword extraction instead of returning
  something empty.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

# ---------------------------------------------------------------------------
# Section detection
# ---------------------------------------------------------------------------

# Canonical section keys and the headings that map onto them. Aliases are
# stored ALREADY NORMALIZED (see ``_normalize_heading``): lowercase, no
# accents, no punctuation.
SECTION_ALIASES: dict[str, frozenset[str]] = {
    "experience": frozenset(
        {
            "experience",
            "experiencia",
            "workexperience",
            "professionalexperience",
            "experiencialaboral",
            "historiallaboral",
            "historialprofesional",
            "employment",
            "empleo",
            "trayectoria",
            "workhistory",
            "experienciaprofesional",
        }
    ),
    "education": frozenset(
        {
            "education",
            "educacion",
            "formacion",
            "formacionacademica",
            "estudios",
            "academicbackground",
            "titulacion",
            "titulos",
            "formacionuniversitaria",
        }
    ),
    "skills": frozenset(
        {
            "skills",
            "habilidades",
            "tecnologias",
            "competencias",
            "technicalskills",
            "herramientas",
            "lenguajes",
            "conocimientos",
            "stack",
            "skillsandtools",
        }
    ),
    "languages": frozenset(
        {
            "languages",
            "idiomas",
            "lenguas",
            "idiomasyotros",
        }
    ),
    # Perfil profesional ("Perfil Profesional", "Resumen Ejecutivo",
    # "About me"): el bloque de texto libre que presentaba la persona.
    # Sin esta sección esas líneas caían al preámbulo y se descartaban,
    # así que el CV estructurado perdía el "about me" y el documento
    # adaptado salía sin la sección PERFIL PROFESIONAL.
    "profile": frozenset(
        {
            "profile",
            "professionalprofile",
            "perfil",
            "perfilprofesional",
            "perfilpersonal",
            "resumen",
            "resumenprofesional",
            "resumenejecutivo",
            "presentacion",
            "about",
            "aboutme",
            "summary",
            "professionalsummary",
            "careersummary",
            "objetivo",
            "objetivoprofesional",
            "objective",
        }
    ),
    # Projects are work samples: they are parsed like experience entries and
    # appended to it, because the adaptation contract (``AdaptedCV``) only
    # knows about ``experience``.
    "projects": frozenset(
        {
            "projects",
            "proyectos",
            "portafolio",
        }
    ),
}


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _normalize_heading(line: str) -> str:
    """Normalize a heading for alias comparison.

    Lowercase, no accents, no punctuation. "EXPERIENCIA (2020 - 2025)"
    and "02 · Experiencia" both collapse to comparable forms.
    """
    ascii_form = _strip_accents(line).lower()
    return re.sub(r"[^a-z0-9]+", "", ascii_form)


def _spaced_heading(line: str) -> str:
    """Same normalization as ``_normalize_heading`` but keeping word gaps.

    The compact form destroys the word boundaries, and the boundaries are
    what tells "EXPERIENCIA EN AUTOMATIZACION" (a heading) from
    "Experiencia del cliente final" (a sentence that happens to start
    with the same word).
    """
    ascii_form = _strip_accents(line).lower()
    return re.sub(r"[^a-z0-9]+", " ", ascii_form).strip()


def _strip_leading_numbering(line: str) -> str:
    """Drop the numbering a CV puts in front of a heading ("02.", "3)")."""
    return re.sub(r"^\s*[\d]{1,2}\s*[\.\)\-:–—]?\s*", "", line).strip()


# Words that may follow a section name and still keep the line a heading:
# "Experiencia Laboral", "Habilidades Tecnicas".
_HEADING_QUALIFIERS = frozenset(
    {
        "en",
        "de",
        "del",
        "la",
        "las",
        "los",
        "y",
        "e",
        "o",
        "laboral",
        "laborales",
        "profesional",
        "profesionales",
        "tecnica",
        "tecnicas",
        "tecnico",
        "tecnicos",
        "general",
        "generales",
        "aplicada",
        "aplicadas",
        "operativa",
        "operativas",
        "relevante",
        "relevantes",
        "principal",
        "principales",
        "actual",
        "anterior",
        "computacional",
        "informacion",
        "informativa",
    }
)

# Longest tail accepted after a section alias ("EXPERIENCIA EN
# AUTOMATIZACION" -> "en automatizacion").
_MAX_HEADING_TAIL = 40


def _looks_like_heading_style(line: str) -> bool:
    """Whether a line is written in the ALL-CAPS style CVs use for headings.

    The prefix rule ("EXPERIENCIA EN AUTOMATIZACION" is the experience
    section) is only safe when the line could not be an ordinary
    sentence: a sentence that starts with the alias word is normal
    Spanish ("Experiencia del usuario"), an ALL-CAPS line is not.
    """
    letters = [char for char in line if char.isalpha()]
    if not letters:
        return False
    uppercase = sum(1 for char in letters if char.isupper())
    return uppercase / len(letters) >= 0.7


def _match_heading(line: str) -> str | None:
    """Return the canonical section key if the line is a section heading.

    A heading is a short line whose normalized text matches an alias. The
    alias may be followed by a colon, by a parenthesized year range, or by
    a qualifier ("EXPERIENCIA EN AUTOMATIZACION", "HABILIDADES
    TECNICAS") -- the CV that came out of the QA run wrote exactly that,
    and the extractor used to miss those sections and hand the adaptation
    a CV with no experience at all.
    """
    candidate = _strip_leading_numbering(line)
    if not candidate or len(candidate) > 60:
        return None
    normalized = _normalize_heading(candidate)
    if not normalized:
        return None
    for key, aliases in SECTION_ALIASES.items():
        if normalized in aliases:
            return key
    # "EXPERIENCIA (2020 - 2025)" / "Experiencia 2020-2025": the alias
    # plus a short tail made only of digits.
    for key, aliases in SECTION_ALIASES.items():
        for alias in aliases:
            if normalized.startswith(alias):
                tail = normalized[len(alias) :]
                if len(tail) <= 12 and tail.isdigit():
                    return key
    # "EXPERIENCIA EN AUTOMATIZACION" / "HABILIDADES TECNICAS": the
    # alias followed by a qualifier, at a word boundary.
    spaced = _spaced_heading(candidate)
    if not spaced:
        return None
    for key, aliases in SECTION_ALIASES.items():
        for alias in aliases:
            if " " in alias:
                continue
            if not spaced.startswith(f"{alias} "):
                continue
            tail = spaced[len(alias) + 1 :]
            if not tail or len(tail) > _MAX_HEADING_TAIL:
                continue
            words = tail.split()
            if _looks_like_heading_style(candidate) or all(
                word in _HEADING_QUALIFIERS for word in words
            ):
                return key
    return None


# Lines that title the DOCUMENT instead of naming the person. Stored
# already normalized (see ``_normalize_heading``). The first text line of
# a PDF is often "CURRICULUM VITAE" or "HOJA DE VIDA"; picking it as the
# candidate's name made the exported Harvard document carry the wrong
# title (and "Unknown" names where every candidate line was a banner).
_DOCUMENT_TITLE_ALIASES = frozenset(
    {
        "curriculumvitae",
        "curriculum",
        "cv",
        "hojadevida",
        "hojadevidaprofesional",
        "resume",
        "resumeprofesional",
        "datospersonales",
    }
)


# A contact line rather than a name: an email, a bare domain ("cv.example
# .com") or a URL with or without scheme ("linkedin.com/in/juan").
_CONTACT_LINE_RE = re.compile(
    r"(@|https?://|www\.|[a-z0-9-]+\.(?:com|net|org|io|dev|co|es|info|me)\b)",
    re.IGNORECASE,
)


def looks_like_person_name(line: str) -> bool:
    """Whether a line reads as a person's name rather than document chrome.

    Used by the name heuristic of ``pdf_parser``: the first usable line of
    the PDF is the name only if it is not a section heading (now that the
    profile sections are recognized, "PERFIL PROFESIONAL" as first line is
    a heading, not a name), not a generic document title, and not a
    contact line (an email address or a link is not a name either).

    Args:
        line: The candidate line, already stripped.

    Returns:
        ``True`` when the line is acceptable as a person's name.
    """
    if _match_heading(line) is not None:
        return False
    if _CONTACT_LINE_RE.search(line):
        return False
    return _normalize_heading(line) not in _DOCUMENT_TITLE_ALIASES


def split_sections(text: str) -> tuple[dict[str, list[str]], list[str]]:
    """Split a CV's lines into sections.

    Args:
        text: Raw CV text.

    Returns:
        ``(sections, preamble)`` where ``sections`` maps a canonical
        section key to its lines, and ``preamble`` holds the lines
        before the first heading (the name, the contact block).
    """
    sections: dict[str, list[str]] = {}
    preamble: list[str] = []
    current: str | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        heading = _match_heading(line)
        if heading:
            current = heading
            sections.setdefault(heading, [])
            continue

        # "EXPERIENCIA: 5 años en fintech" — heading with inline content.
        inline = re.match(r"^([^:]{3,40}):\s*(.+)$", line)
        if inline:
            heading = _match_heading(inline.group(1))
            if heading:
                current = heading
                sections.setdefault(heading, [])
                rest = inline.group(2).strip()
                if rest:
                    sections[heading].append(rest)
                continue

        if current is None:
            preamble.append(line)
        else:
            sections[current].append(line)

    return sections, preamble


# ---------------------------------------------------------------------------
# Entry parsing (experience / education)
# ---------------------------------------------------------------------------

_BULLET_RE = re.compile(r"^\s*[-•*·▪◦–—]\s+")

# A year (with an optional month) on either side of a range.
_YEAR = r"(?:19|20)\d{2}"
_MONTH = r"(?:[A-Za-z]{3,9}\.?)(?:\s+de)?"
_DATES_RE = re.compile(
    rf"(?P<dates>(?:{_MONTH}\s+)?{_YEAR}"
    rf"(?:\s*(?:[-–—/|]|\bto\b|\ba\b)\s*"
    rf"(?:{_MONTH}\s+)?(?:{_YEAR}|present\w*|actualidad|current\w*|now|hoy))?)",
    re.IGNORECASE,
)

# Words that identify a job title, used to decide which side of a
# separator is the title and which is the company.
_JOB_KEYWORDS = (
    "engineer",
    "developer",
    "programmer",
    "manager",
    "analyst",
    "designer",
    "lead",
    "head",
    "consultant",
    "specialist",
    "director",
    "coordinator",
    "architect",
    "administrator",
    "scientist",
    "researcher",
    "teacher",
    "professor",
    "intern",
    "freelancer",
    "ingeniero",
    "desarrollador",
    "programador",
    "gerente",
    "analista",
    "diseñador",
    "coordinador",
    "director",
    "consultor",
    "especialista",
    "administrador",
    "cientifico",
    "investigador",
    "docente",
    "profesor",
    "practicante",
    "scientist",
)

# Separators between the title and the company. The strong ones (",",
# "|", "@") are tried first: a line can carry both ("SGAB - Sistema de
# Gestion | Full Stack Development") and splitting on the weak dash
# there would leave the company holding the rest of the title.
_TITLE_COMPANY_SEPARATORS = (",", " | ", " @ ", " - ", " — ", " – ", " at ", " en ")


def _strip_bullet(line: str) -> str:
    return _BULLET_RE.sub("", line).strip()


def _has_year(line: str) -> bool:
    return bool(re.search(_YEAR, line))


def _extract_dates(line: str) -> str:
    """Return the date span of a line, or "" when it has none."""
    match = _DATES_RE.search(line)
    return match.group("dates").strip() if match else ""


def _remove_dates(line: str, dates: str) -> str:
    """Remove the date span (and the brackets around it) from a line."""
    without = line.replace(dates, " ")
    without = re.sub(r"[\(\[\{]\s*[\)\]\}]", " ", without)
    without = re.sub(r"[\(\[\{]\s*", " ", without)
    return re.sub(r"\s{2,}", " ", without).strip(" \t-|,·•")


def _is_dates_only(line: str) -> bool:
    """Whether a line holds nothing but a date span.

    Many CVs write the entry header on two lines::

        Analista de Datos & Automatización | Gobernación del Archipiélago
        Enero 2026 - Presente

    The extractor used to read the second line as a new entry (with the
    date as its title) and lost the real title, which then made the
    honesty validator reject every adaptation of that CV.
    """
    dates = _extract_dates(line)
    if not dates:
        return False
    remainder = line.replace(dates, " ").strip(" \t-|,·•")
    if not remainder:
        return True
    # "2023 - 2026 (7° Semestre)" — the qualifier belongs to the dates.
    if remainder.startswith("(") and remainder.endswith(")"):
        return True
    return False


def _split_title_company(remainder: str) -> tuple[str, str]:
    """Split "Puesto, Empresa" into its two halves.

    The order varies by CV ("Puesto, Empresa", "Puesto - Empresa",
    "Empresa | Puesto"), so the job-keyword test decides when both
    halves look like plausible titles. When only one separator is
    present, the left side is the title — that is the dominant format.
    """
    if not remainder:
        return "", ""
    for separator in _TITLE_COMPANY_SEPARATORS:
        if separator not in remainder:
            continue
        left, right = remainder.split(separator, 1)
        left, right = left.strip(), right.strip()
        if not left:
            return "", right
        if not right:
            return left, ""
        left_low, right_low = left.lower(), right.lower()
        left_is_job = any(word in left_low for word in _JOB_KEYWORDS)
        right_is_job = any(word in right_low for word in _JOB_KEYWORDS)
        if right_is_job and not left_is_job:
            return right, left
        if left_is_job and not right_is_job:
            return left, right
        return left, right
    return remainder, ""


def _looks_like_entry_header(line: str) -> bool:
    """Whether a line opens a new entry instead of continuing one.

    "Puesto | Empresa" and "Puesto @ Empresa" are header shapes a CV
    writes when the dates go on the next line. A plain comma is not
    enough on its own (a bullet may contain one), so it only counts when
    the left side reads like a job title.
    """
    if " | " in line or " @ " in line:
        return True
    if ", " in line:
        left = line.split(",", 1)[0].lower()
        if any(word in left for word in _JOB_KEYWORDS):
            return True
    return False


def _looks_like_bullet(line: str) -> bool:
    """A line reads like body text (a bullet) rather than like a title."""
    if len(line) > 45:
        return True
    return line.endswith((".", ":", ";")) and len(line) > 20


def _is_entry_header(line: str) -> bool:
    """Is this line the header of an entry (title + company + dates)?

    The date span is the strongest signal, but a bare year is not
    enough: a bullet can mention a year. The header shape is therefore
    "a date span that is bracketed, or that ends the line, in a line
    that also carries a title".
    """
    if _BULLET_RE.match(line):
        return False
    match = _DATES_RE.search(line)
    if not match:
        return False
    head = line[: match.start()].strip()
    tail = line[match.end() :].strip()
    bracketed = head.endswith(("(", "[", "{"))
    if bracketed:
        return True
    if tail:
        return False
    return bool(head) and len(head) <= 60


def parse_entries(lines: list[str]) -> list[dict[str, Any]]:
    """Parse the entries of an experience / education section.

    The state machine is deliberately simple:

    * a line with a bullet marker is body text of the current entry;
    * a line that holds nothing but a date span completes the entry whose
      title is on the previous line;
    * a line with a date span is the header of a NEW entry;
    * a line shaped like a header ("Puesto | Empresa") opens the next
      entry, even before its dates arrive;
    * any other line belongs to the entry being read — as its title, as
      its company, or as body text, depending on what is already known.

    Args:
        lines: The lines of one section.

    Returns:
        A list of entries with ``title``, ``company``, ``dates`` and
        ``description`` (the bullets, in order). An entry without
        bullets has an empty description.
    """
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    pending: str | None = None

    def start_entry(title: str, company: str, dates: str) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "title": title,
            "company": company,
            "dates": dates,
            "description": [],
        }
        entries.append(entry)
        return entry

    def looks_like_job_title(text: str) -> bool:
        lowered = text.lower()
        return any(word in lowered for word in _JOB_KEYWORDS)

    def split_header(header: str) -> tuple[str, str]:
        """Split a pending header line into its title and its company."""
        title, company = _split_title_company(header)
        if not title and company:
            title, company = company, ""
        return title, company

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue

        # 1. Explicit bullet marker.
        if _BULLET_RE.match(line):
            text = _strip_bullet(line)
            if text:
                if current is None:
                    title, company = split_header(pending or "")
                    current = start_entry(title, company, "")
                    pending = None
                current["description"].append(text)
            continue

        # 2. A line that holds nothing but the dates of the entry whose
        #    title is on the previous line.
        if _is_dates_only(line):
            dates = _extract_dates(line)
            if current is None:
                title, company = split_header(pending or "")
                current = start_entry(title, company, dates)
                pending = None
            elif not current["dates"]:
                current["dates"] = dates
            else:
                current = start_entry("", "", dates)
            continue

        # 3. Header of a new entry (dates on the same line).
        if _is_entry_header(line):
            dates = _extract_dates(line)
            remainder = _remove_dates(line, dates)
            title, company = _split_title_company(remainder)
            if not title and pending:
                title = pending
                pending = None
            elif title and pending:
                # "Nubank | 2021 - 2023" after a standalone title line.
                if not looks_like_job_title(title):
                    company = title
                    title, pending = pending, None
            current = start_entry(title, company, dates)
            continue

        # 4. A line shaped like a header opens the NEXT entry: "Puesto |
        #    Empresa" with the dates on the following line.
        if _looks_like_entry_header(line):
            if current is not None and current["title"] and current["company"]:
                pending = line
                current = None
            elif current is None:
                pending = line
            else:
                # The current entry is still incomplete: the line is one
                # of its fields.
                if not current["title"]:
                    current["title"] = line
                elif not current["company"]:
                    current["company"] = line
                else:
                    current["description"].append(line)
            continue

        # 5. A plain line inside the entry being read.
        if current is not None:
            if not current["title"] and not current["company"]:
                current["title"] = line
                continue
            if current["title"] and not current["company"]:
                # The company line and the title line are easy to mix up
                # ("Nubank" then "Senior Backend Engineer"). The job
                # keyword settles it.
                if looks_like_job_title(line) and not looks_like_job_title(current["title"]):
                    current["title"] = line
                else:
                    current["company"] = line
                continue
            current["description"].append(line)
            continue

        # 6. No entry yet: this line may be the title of the next one.
        if pending and not looks_like_job_title(pending) and looks_like_job_title(line):
            # Two plain lines before any dates: title, then company.
            current = start_entry(pending, line, "")
            pending = None
            continue
        pending = line

    return entries


# ---------------------------------------------------------------------------
# Simple sections
# ---------------------------------------------------------------------------

_SKILL_SPLIT_RE = re.compile(r"\s*[,;|·•]\s*|\s{2,}")

# "Automatización & ETL: Python Scripts, Pipelines ETL" — the part before
# the colon is the CATEGORY, the part after it is the list of skills.
_SKILL_CATEGORY_RE = re.compile(r"^[^:]{3,40}:\s*(.+)$")


def parse_skills(lines: list[str]) -> list[str]:
    """Parse a skills section into an ordered list of skill names.

    The user's own wording is preserved ("FastAPI", "CI/CD"); the
    keyword extractor is only a fallback for CVs without the section.

    A CV that groups its skills under a category ("IA & Machine Learning:
    GPT-4/OpenAI API, LLMs, PyTorch") yields the technologies, not the
    category: the category is a label, and handing it to the model as a
    skill makes the adaptation look like it invented one.
    """
    skills: list[str] = []
    seen: set[str] = set()
    for line in lines:
        for raw in _SKILL_SPLIT_RE.split(line):
            skill = _strip_bullet(raw).strip(" .•-–—|·\t()[]")
            if not skill or len(skill) > 40:
                continue
            category = _SKILL_CATEGORY_RE.match(skill)
            if category:
                skill = category.group(1).strip(" .•-–—|·\t()[]")
                if not skill or len(skill) > 40:
                    continue
            key = skill.lower()
            if key in seen:
                continue
            seen.add(key)
            skills.append(skill)
    return skills[:30]


def parse_languages(lines: list[str]) -> list[str]:
    """Parse a languages section into a list of language names.

    The contract of ``AdaptedCV.languages`` is a list of strings, so the
    level ("nativo", "B2") is dropped on purpose — the exporter renders
    the names.
    """
    languages: list[str] = []
    seen: set[str] = set()
    for line in lines:
        for raw in re.split(r"\s*[,;|·]\s*", line):
            name = _strip_bullet(raw).strip()
            if not name:
                continue
            # "Español (nativo)" / "English - Intermediate" -> "Español"
            name = re.split(r"\s*[\(\[]|\s+[-–—]\s+", name)[0].strip()
            if not name or len(name) > 40:
                continue
            key = name.lower()
            if key in seen:
                continue
            seen.add(key)
            languages.append(name)
    return languages[:10]


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def build_structured(
    text: str,
    *,
    full_name: str | None,
    email: str | None,
    phone: str | None,
    location: str | None,
    legacy_skills: list[str],
    legacy_experience: list[dict[str, Any]],
    legacy_education: list[dict[str, Any]],
    legacy_languages: list[str],
) -> dict[str, Any]:
    """Build the structured CV, preferring the section-aware parse.

    Args:
        text: Raw CV text.
        full_name: Name extracted by the caller.
        email: Email extracted by the caller.
        phone: Phone extracted by the caller.
        location: Location extracted by the caller.
        legacy_skills: Skills from the keyword extractor (fallback).
        legacy_experience: Experience from the keyword extractor (fallback).
        legacy_education: Education from the keyword extractor (fallback).
        legacy_languages: Languages from the keyword extractor (fallback).

    Returns:
        The structured CV dict. Sections that could not be parsed fall
        back to the keyword extraction, so a CV without recognizable
        headings still produces a usable (if thinner) payload. The
        profile section ("Perfil Profesional" / "Resumen" / "About me")
        becomes ``summary``; without the section the key is ``None``.
    """
    sections, _preamble = split_sections(text)

    experience: list[dict[str, Any]] = []
    if "experience" in sections:
        experience = parse_entries(sections["experience"])
    # Projects are work samples: they are experience for every purpose of
    # the adaptation contract, so they join the same list. A CV whose
    # projects live under their own heading used to lose them entirely.
    if "projects" in sections:
        experience.extend(parse_entries(sections["projects"]))
    if not experience:
        experience = legacy_experience

    education: list[dict[str, Any]] = []
    if "education" in sections:
        education = parse_entries(sections["education"])
    if not education:
        education = legacy_education

    skills: list[str] = []
    if "skills" in sections:
        skills = parse_skills(sections["skills"])
    if not skills:
        skills = legacy_skills

    languages: list[str] = []
    if "languages" in sections:
        languages = parse_languages(sections["languages"])
    if not languages:
        languages = legacy_languages

    # The profile section is free text: joined it becomes the summary the
    # exporter renders under "PERFIL PROFESIONAL". There is no keyword
    # fallback for it — a CV without the section simply has no summary,
    # and inventing one would be dishonest.
    summary = " ".join(sections.get("profile", [])).strip() or None

    # The description of an entry is a list while parsing; the stored
    # shape is a single string (the validator and the exporter expect
    # text).
    for entry in experience:
        description = entry.get("description")
        if isinstance(description, list):
            entry["description"] = "\n".join(description)

    # Education reuses the experience entry shape, where the second
    # field is called "company". Rename it to "institution" so the
    # education entries read as what they are (and match the keys the
    # structured editor writes).
    for entry in education:
        if "company" in entry:
            entry["institution"] = entry.pop("company")

    return {
        "full_name": full_name or "Unknown",
        "email": email,
        "phone": phone,
        "location": location,
        "summary": summary,
        "experience": experience,
        "education": education,
        "skills": skills,
        "languages": languages,
    }

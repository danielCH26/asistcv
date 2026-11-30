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
  list of dicts, ``languages`` as a list of strings). The adaptation
  runner and the honesty validator keep working unchanged.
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


def _strip_leading_numbering(line: str) -> str:
    """Drop the numbering a CV puts in front of a heading ("02.", "3)")."""
    return re.sub(r"^\s*[\d]{1,2}\s*[\.\)\-:–—]?\s*", "", line).strip()


def _match_heading(line: str) -> str | None:
    """Return the canonical section key if the line is a section heading.

    A heading is a short line whose normalized text matches an alias.
    "EXPERIENCIA:" and "Experiencia (2020 - 2025)" also match: the
    alias may be followed by a colon or by a parenthesized year range.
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
    return None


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

# Separators between the title and the company, most common first.
_TITLE_COMPANY_SEPARATORS = (",", " - ", " — ", " – ", " | ", " @ ", " at ", " en ")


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
    * a line with a date span is the header of a NEW entry;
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
    pending_title: str | None = None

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

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue

        # 1. Explicit bullet marker.
        if _BULLET_RE.match(line):
            text = _strip_bullet(line)
            if text:
                if current is None:
                    current = start_entry(pending_title or "", "", "")
                    pending_title = None
                current["description"].append(text)
            continue

        # 2. Header of a new entry.
        if _is_entry_header(line):
            dates = _extract_dates(line)
            remainder = _remove_dates(line, dates)
            title, company = _split_title_company(remainder)
            if not title and pending_title:
                title, pending_title = pending_title, None
            elif title and pending_title:
                # "Nubank | 2021 - 2023" after a standalone title line.
                if not looks_like_job_title(title):
                    company = title
                    title, pending_title = pending_title, None
            current = start_entry(title, company, dates)
            continue

        # 3. A plain line inside the entry being read.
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

        # 4. No entry yet: this line may be the title of the next one.
        if pending_title and not looks_like_job_title(pending_title) and looks_like_job_title(line):
            # Two plain lines before any dates: title, then company.
            current = start_entry(pending_title, line, "")
            pending_title = None
            continue
        pending_title = line

    return entries


# ---------------------------------------------------------------------------
# Simple sections
# ---------------------------------------------------------------------------

_SKILL_SPLIT_RE = re.compile(r"\s*[,;|·•]\s*|\s{2,}")


def parse_skills(lines: list[str]) -> list[str]:
    """Parse a skills section into an ordered list of skill names.

    The user's own wording is preserved ("FastAPI", "CI/CD"); the
    keyword extractor is only a fallback for CVs without the section.
    """
    skills: list[str] = []
    seen: set[str] = set()
    for line in lines:
        for raw in _SKILL_SPLIT_RE.split(line):
            skill = _strip_bullet(raw).strip(" .•-–—|·\t")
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
        headings still produces a usable (if thinner) payload.
    """
    sections, _preamble = split_sections(text)

    experience: list[dict[str, Any]] = []
    if "experience" in sections:
        experience = parse_entries(sections["experience"])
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
        "experience": experience,
        "education": education,
        "skills": skills,
        "languages": languages,
    }

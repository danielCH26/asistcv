"""
PDF parser service with pypdf and pdfminer.six fallback.

Extracts raw text, detects locale, and builds structured CV data.
Size limits are enforced by the upload endpoint (see api/v1/cvs.py).
"""
import io
import re
import unicodedata
from dataclasses import dataclass

from pypdf import PdfReader

from app.core.logging import get_logger

logger = get_logger(__name__)


class PDFParseError(Exception):
    """Raised when PDF parsing fails completely."""
    def __init__(self, message: str, cv_id_tentative: str | None = None):
        super().__init__(message)
        self.cv_id_tentative = cv_id_tentative


class PDFNoTextError(PDFParseError):
    """Raised when PDF has no extractable text (scanned/image-only)."""
    pass


@dataclass
class ParsedCV:
    """Result of PDF parsing."""
    raw_text: str
    structured: dict
    detected_locale: str


def extract_text_with_pypdf(file_content: bytes) -> str | None:
    """Extract text using pypdf.

    Returns None if extraction fails.
    """
    try:
        reader = PdfReader(io.BytesIO(file_content), strict=False)
        text_parts = []

        for page in reader.pages:
            text = page.extract_text()
            if text:
                text_parts.append(text)

        return "\n".join(text_parts) if text_parts else None

    except Exception as e:
        logger.warning("pypdf_extraction_failed", error=str(e))
        return None


def extract_text_with_pdfminer(file_content: bytes) -> str | None:
    """Extract text using pdfminer.six as fallback.

    Returns None if extraction fails.
    """
    try:
        from pdfminer.high_level import extract_text

        text = extract_text(io.BytesIO(file_content))
        return text if text else None

    except Exception as e:
        logger.warning("pdfminer_extraction_failed", error=str(e))
        return None


def detect_locale(text: str) -> str:
    """Detect locale from extracted text.

    Simple heuristic: count Spanish vs English common words.
    """
    spanish_indicators = {"el", "la", "de", "en", "que", "es", "por", "con", "para", "experiencia", "educación", "habilidades"}
    english_indicators = {"the", "and", "for", "with", "experience", "education", "skills", "work", "company"}

    text_lower = text.lower()
    words = set(text_lower.split())

    spanish_count = len(words & spanish_indicators)
    english_count = len(words & english_indicators)

    if spanish_count > english_count:
        return "es"
    elif english_count > spanish_count:
        return "en"
    else:
        return "es"  # Default to Spanish


def parse_pdf(file_content: bytes) -> ParsedCV:
    """Parse PDF and extract text and structured data.

    Args:
        file_content: Raw PDF bytes

    Returns:
        ParsedCV with raw_text, structured data, and detected_locale

    Raises:
        PDFParseError: If both pypdf and pdfminer fail
    """
    # Try pypdf first
    raw_text = extract_text_with_pypdf(file_content)

    # Fallback to pdfminer if pypdf failed
    if raw_text is None:
        logger.info("falling_back_to_pdfminer")
        raw_text = extract_text_with_pdfminer(file_content)

    # If both failed, raise error
    if raw_text is None:
        raise PDFParseError("Failed to extract text from PDF using both pypdf and pdfminer")

    # Check if we got meaningful text - distinguish "no text" from "parse failed"
    if raw_text is not None and len(raw_text.strip()) < 50:
        raise PDFNoTextError("PDF contains no extractable text")

    # Detect locale
    detected_locale = detect_locale(raw_text)

    # Build structured data
    structured = _build_structured_cv(raw_text, detected_locale)

    return ParsedCV(
        raw_text=raw_text,
        structured=structured,
        detected_locale=detected_locale
    )


# Common programming/tech skills for extraction
TECH_SKILLS = {
    "python", "java", "javascript", "typescript", "c++", "c#", "ruby", "go", "rust",
    "php", "swift", "kotlin", "scala", "r", "matlab", "sql", "html", "css",
    "react", "angular", "vue", "node", "django", "flask", "spring", "rails",
    "docker", "kubernetes", "aws", "azure", "gcp", "terraform", "ansible",
    "git", "jenkins", "ci/cd", "linux", "unix", "bash", "shell",
    "machine learning", "deep learning", "tensorflow", "pytorch", "keras",
    "nlp", "computer vision", "data science", "big data", "hadoop", "spark",
    "mongodb", "postgresql", "mysql", "redis", "elasticsearch", "graphql", "rest",
    "agile", "scrum", "jira", "confluence", "uml", "microservices", "api",
    "rest api", "graphql api", "oauth", "jwt", "docker-compose",
    " pandas", "numpy", "scipy", "sklearn", "pillow", "opencv",
}

# Common city names for location extraction
COMMON_CITIES = {
    "madrid", "barcelona", "valencia", "sevilla", "bilbao", "malaga",
    "buenos aires", "mexico city", "bogota", "lima", "santiago",
    "new york", "los angeles", "san francisco", "chicago", "seattle",
    "london", "paris", "berlin", "amsterdam", "lisbon", "dublin",
    "tokyo", "singapore", "hong kong", "sydney", "melbourne",
}


def _extract_skills(text: str) -> list[str]:
    """Extract skills from text using keyword matching.

    ``TECH_SKILLS`` is a set, so iterating it directly gave a different
    order on every process (string hashing is randomized), and the
    ``[:15]`` cut then kept a DIFFERENT set of skills for the same CV on
    every upload. The order is fixed here so the fallback is stable.
    """
    text_lower = text.lower()
    found = []
    for skill in sorted(TECH_SKILLS):
        if skill in text_lower:
            # Normalize: title case for multi-word, capitalize for single
            if " " in skill:
                found.append(skill.title())
            else:
                found.append(skill.upper())
    # Dedupe while preserving order
    seen = set()
    unique = []
    for s in found:
        if s.lower() not in seen:
            seen.add(s.lower())
            unique.append(s)
    return unique[:15]  # Limit to 15 skills


def _extract_experience_years(text: str) -> list[dict]:
    """Extract experience years using regex patterns."""
    import re
    experiences = []

    # Pattern: "X años de experiencia" or "X years of experience"
    years_pattern = r'(\d+)\s*(?:años|anos|years)\s*(?:de\s*)?(?:experiencia|experience)'
    matches = re.findall(years_pattern, text, re.IGNORECASE)

    for match in matches:
        years = int(match)
        if 0 < years <= 40:  # Reasonable range
            experiences.append({
                "years": years,
                "description": f"{years} years of professional experience"
            })

    # Also look for date ranges like "2020-2023" or "01/2020 - 12/2023"
    date_range_pattern = r'(?:from\s*)?(\d{4})\s*[-–/to]+\s*(\d{4}|present|current)'
    date_matches = re.findall(date_range_pattern, text, re.IGNORECASE)

    for start, end in date_matches:
        if start.isdigit() and len(start) == 4:
            if end.lower() in ("present", "current"):
                end_year = 2026  # Current year
            elif end.isdigit() and len(end) == 4:
                end_year = int(end)
            else:
                continue
            exp_years = end_year - int(start)
            if 0 < exp_years <= 40:
                experiences.append({
                    "years": exp_years,
                    "description": f"Experience from {start} to {end_year}"
                })

    return experiences[:5]  # Limit to 5 entries


def _extract_location(text: str) -> str | None:
    """Extract location (city) from text."""
    text_lower = text.lower()
    for city in COMMON_CITIES:
        if city in text_lower:
            # Title case for output
            return city.title()
    return None


def _extract_education_keywords(text: str) -> list[dict]:
    """Fallback education extraction: keyword presence only.

    Used when the CV has no education section to parse. The payload is
    a placeholder (``{"level": ..., "description": ...}``) — the
    section-aware parser in ``cv_extractor`` is what produces real
    entries.
    """
    education = []
    edu_keywords = ["universidad", "university", "licenciatura", "grado", "degree", "master", "máster", "phd", "doctorado"]
    text_lower = text.lower()
    for kw in edu_keywords:
        if kw in text_lower:
            education.append({"level": kw.title(), "description": f"Education with {kw}"})
            break
    return education


def _extract_language_names(text: str) -> list[str]:
    """Fallback language extraction: keyword presence only.

    Used when the CV has no languages section to parse.
    """
    languages = []
    lang_keywords = {"español": "Spanish", "english": "English", "francés": "French", "alemán": "German", "chino": "Chinese", "portugués": "Portuguese"}
    text_lower = text.lower()
    for kw, lang in lang_keywords.items():
        if kw in text_lower:
            languages.append(lang)
    return languages


# A continuation of a wrapped name: 1-4 words, each one of —
#   * a Titlecase word, optionally hyphenated ("Córdoba", "García-Pérez");
#   * an ALL-CAPS word ("CÓRDONA HOWARD": many templates set the whole
#     name in caps, so requiring Titlecase truncated those surnames);
#   * a lowercase surname particle ("de", "del", "la", "van", "y"...).
# The line below the name is usually the headline ("Ingeniero de
# Automatización & Integraciones"), which carries symbols or role words
# and must NOT be absorbed into the name.
_TITLE_WORD_RE = re.compile(
    r"[A-ZÁÉÍÓÚÜÑ][a-záéíóúüñ'’]*(?:-[A-ZÁÉÍÓÚÜÑ][a-záéíóúüñ'’]*)*"
)
_CAPS_WORD_RE = re.compile(
    r"[A-ZÁÉÍÓÚÜÑ][A-ZÁÉÍÓÚÜÑ'’]*(?:-[A-ZÁÉÍÓÚÜÑ][A-ZÁÉÍÓÚÜÑ'’]*)*"
)
_NAME_PARTICLES = frozenset(
    {"de", "del", "la", "las", "los", "y", "e", "da", "di", "van", "von"}
)

# Role words (ES/EN, accent-stripped, lowercase): a line carrying one of
# these is a job headline, never a wrapped surname ("Software Engineer"
# is Titlecase too — Titlecase alone cannot tell them apart). This is
# what lets ALL-CAPS lines into the name without swallowing all-caps
# headlines like "INGENIERO DE AUTOMATIZACIÓN".
_ROLE_WORDS = frozenset(
    {
        "ingeniero", "ingeniera", "engineer", "developer", "desarrollador",
        "desarrolladora", "analista", "analyst", "consultor", "consultora",
        "consultant", "manager", "gerente", "disenador", "disenadora",
        "designer", "arquitecto", "arquitecta", "architect", "cientifico",
        "cientifica", "scientist", "especialista", "specialist", "tecnico",
        "tecnica", "technician", "lead", "senior", "junior", "devops",
        "data", "full", "stack",
    }
)


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _is_name_word(word: str) -> bool:
    """One word of a wrapped name: Titlecase, ALL-CAPS or a particle."""
    bare = word[:-1] if word.endswith(".") else word
    if bare in _NAME_PARTICLES:
        return True
    return bool(_TITLE_WORD_RE.fullmatch(bare) or _CAPS_WORD_RE.fullmatch(bare))


def _is_name_continuation(line: str) -> bool:
    """Whether a line right below the name line continues the name."""
    words = line.split()
    if not 1 <= len(words) <= 4:
        return False
    if not all(_is_name_word(word) for word in words):
        return False
    stripped = {word.lower() for word in _strip_accents(line.lower()).split()}
    return not stripped & _ROLE_WORDS


def _build_structured_cv(text: str, locale: str) -> dict:
    """Build structured CV data from extracted text.

    Delegates to ``cv_extractor``: the section-aware parser owns the
    experience / education / skills / languages extraction, and the
    keyword extractors in this module stay as the fallback for CVs
    without recognizable section headings.
    """
    from app.services import cv_extractor

    lines = text.split("\n")

    # Extract email
    email_pattern = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
    emails = re.findall(email_pattern, text)
    email = emails[0] if emails else None

    # Extract phone (various formats)
    phone_pattern = r'(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}'
    phones = re.findall(phone_pattern, text)
    phone = phones[0] if phones else None

    # Extract name (first line of the top block that can be a person's
    # name). The old rule took the first short line without digits, so a
    # CV opening with "CURRICULUM VITAE" carried that banner as the name:
    # the adapted Harvard document titled itself "CURRICULUM VITAE" and
    # the filename followed. Headings and document titles are rejected;
    # the digits/length rules stay (contact lines and dates are out).
    #
    # A name wrapped on the next line is absorbed: consecutive lines that
    # also read as a person name AND are Titlecase-only words belong to
    # the name ("Daniel Elias" / "Córdoba Howard" -> one full name). The
    # headline below them fails the Titlecase test and stops the run.
    name = None
    top = [line.strip() for line in lines[:5]]
    for idx, line in enumerate(top):
        if line and 2 <= len(line) <= 100 and not any(c.isdigit() for c in line):
            if not cv_extractor.looks_like_person_name(line):
                continue
            parts = [line]
            for nxt in top[idx + 1 :]:
                if (
                    len(parts) >= 3
                    or not nxt
                    or not (2 <= len(nxt) <= 100)
                    or any(c.isdigit() for c in nxt)
                    or not cv_extractor.looks_like_person_name(nxt)
                    or not _is_name_continuation(nxt)
                ):
                    break
                parts.append(nxt)
            name = " ".join(parts)
            break

    return cv_extractor.build_structured(
        text,
        full_name=name,
        email=email,
        phone=phone,
        location=_extract_location(text),
        legacy_skills=_extract_skills(text),
        legacy_experience=_extract_experience_years(text),
        legacy_education=_extract_education_keywords(text),
        legacy_languages=_extract_language_names(text),
    )

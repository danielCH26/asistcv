"""
CV export service: renders a structured CV to PDF or DOCX, in the
Harvard (classic academic) layout.

Why a renderer instead of "download the uploaded file"
------------------------------------------------------
The product has two kinds of CV material:

* ``users_cvs.raw_blob`` — the PDF the user uploaded. That file is the
  user's own document; the app does not need to re-serve it.
* ``users_cvs.structured`` and ``cv_adaptations.adapted_cv_json`` — the
  structured form the product produces (and, for the adaptation, the one
  the user actually wants to send). Those exist only as JSON in the
  database: there was NO way to get them out of the app as a document.

This module is that way out. It takes either structured payload and
returns a real document (PDF or Word) the user can attach to an
application.

The Harvard layout
------------------
Both formats follow the classic Harvard template:

* the name, centered, bold and in caps;
* the contact line, centered, below it;
* section headings in bold caps with a rule underneath;
* each entry as a bold headline with the dates aligned to the right;
* the institution / role in italics;
* bullets with a hanging indent.

ATS constraints (the reason the layout is so plain)
---------------------------------------------------
The output is meant to survive an applicant tracking system, which
means:

* ONE column — no sidebars, no two-column layouts;
* NO tables, text boxes or frames — the dates are aligned with a custom
  flowable, so the content stream stays a plain sequence of text;
* real text, never images;
* standard, widely available fonts (Arial/Helvetica family);
* recognizable section headings ("EXPERIENCIA PROFESIONAL",
  "EDUCACIÓN", "HABILIDADES"...) so the parser can bucket them.

Content model
-------------
Both formats are rendered from ONE intermediate document model
(:class:`CVDoc`), so the PDF and the DOCX always carry the same content
and cannot drift apart.
"""
from __future__ import annotations

import io
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any
from xml.sax.saxutils import escape

# Formats accepted by the export endpoints.
FORMAT_PDF = "pdf"
FORMAT_DOCX = "docx"
SUPPORTED_FORMATS = (FORMAT_PDF, FORMAT_DOCX)

# Media type per format.
MEDIA_TYPES = {
    FORMAT_PDF: "application/pdf",
    FORMAT_DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

# Extension per format.
EXTENSIONS = {FORMAT_PDF: "pdf", FORMAT_DOCX: "docx"}

# Canonical section headings (the product's language).
HEADING_SUMMARY = "PERFIL PROFESIONAL"
HEADING_EDUCATION = "EDUCACIÓN"
HEADING_EXPERIENCE = "EXPERIENCIA PROFESIONAL"
HEADING_PROJECTS = "PROYECTOS"
HEADING_SKILLS = "HABILIDADES"
HEADING_ACHIEVEMENTS = "LOGROS DESTACADOS"
HEADING_LANGUAGES = "IDIOMAS"

# The order the sections are rendered in (Harvard order).
# "projects" is the portfolio the adaptation moved out of the work
# experience; it replaced the old "programs" section, which rendered the
# SAME list a second time (the export showed PROYECTOS and PROGRAMAS with
# the same entries).
SECTION_ORDER = (
    "education",
    "experience",
    "projects",
    "skills",
    "achievements",
    "languages",
)

# Key aliases used to pull a title out of a free-form entry.
_TITLE_KEYS = ("title", "role", "position", "degree", "study", "career")
_META_KEYS = ("company", "employer", "organization", "institution", "school", "university")
_DATE_KEYS = ("dates", "date", "period", "years", "year", "start", "end")
_LANGUAGE_KEYS = ("name", "language", "idioma")
_LEVEL_KEYS = ("level", "fluency", "proficiency")


@dataclass
class CVEntry:
    """One block of a CV section (a job, a degree, a language).

    Attributes:
        title: Main line (job title, degree name, language name).
        subtitle: Secondary line shown in italics (institution, level).
        company: The company of an experience entry (bold, before the
            title).
        dates: The date range, aligned to the right of the headline.
        bullets: Body lines — the rewritten bullets of an experience.
        details: Extra ``key: value`` lines for entries that do not fit
            the title/subtitle/bullets shape.
    """

    title: str = ""
    subtitle: str = ""
    company: str = ""
    dates: str = ""
    bullets: list[str] = field(default_factory=list)
    details: list[str] = field(default_factory=list)


@dataclass
class CVDoc:
    """Format-agnostic CV document.

    Attributes:
        name: Candidate's full name.
        contact: Contact lines (email / phone / location).
        summary: The professional profile paragraph.
        sections: Ordered sections, each with a kind, a heading and its
            entries.
    """

    name: str = ""
    contact: list[str] = field(default_factory=list)
    summary: str = ""
    sections: list[tuple[str, str, list[CVEntry]]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Building the document model
# ---------------------------------------------------------------------------


def _as_list(value: Any) -> list[Any]:
    """Coerce a loose structured field into a list."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, dict):
        return [value]
    return [value]


def _first_str(entry: dict[str, Any], keys: tuple[str, ...]) -> str:
    """Return the first non-empty string among ``keys``."""
    for key in keys:
        raw = entry.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return str(raw)
    return ""


def split_bullets(text: str) -> list[str]:
    """Split a description blob into bullet lines.

    Handles the two shapes a description can arrive in: a newline
    separated blob, or a blob with ``-``/``•``/``*`` bullet markers.
    """
    if not text:
        return []
    lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        stripped = re.sub(r"^[-•*·]\s*", "", line).strip()
        if stripped:
            lines.append(stripped)
    return lines


def _build_experience(raw: Any) -> list[CVEntry]:
    entries: list[CVEntry] = []
    for item in _as_list(raw):
        if not isinstance(item, dict):
            text = str(item).strip()
            if text:
                entries.append(CVEntry(bullets=split_bullets(text)))
            continue
        title = _first_str(item, _TITLE_KEYS)
        company = _first_str(item, _META_KEYS)
        dates = _first_str(item, _DATE_KEYS)
        description = item.get("description")
        bullets: list[str] = []
        if isinstance(description, list):
            bullets = [str(d).strip() for d in description if str(d).strip()]
        elif isinstance(description, str):
            bullets = split_bullets(description)
        elif isinstance(description, dict):
            bullets = split_bullets(str(description.get("text") or ""))

        details = []
        if not title and not company and not dates:
            # Nothing recognisable: surface the raw mapping so the user
            # still sees their data in the export.
            details = [f"{k}: {v}" for k, v in item.items() if v not in (None, "", [], {})]
        entries.append(
            CVEntry(
                title=title,
                company=company,
                dates=dates,
                bullets=bullets,
                details=details,
            )
        )
    return entries


def _build_education(raw: Any) -> list[CVEntry]:
    entries: list[CVEntry] = []
    for item in _as_list(raw):
        if not isinstance(item, dict):
            text = str(item).strip()
            if text:
                entries.append(CVEntry(title=text))
            continue
        title = _first_str(item, _TITLE_KEYS)
        institution = _first_str(item, _META_KEYS)
        dates = _first_str(item, _DATE_KEYS)
        consumed = set(_TITLE_KEYS) | set(_META_KEYS) | set(_DATE_KEYS)
        details = [
            f"{k}: {v}"
            for k, v in item.items()
            if k not in consumed and v not in (None, "", [], {})
        ]
        entries.append(
            CVEntry(title=title, subtitle=institution, dates=dates, details=details)
        )
    return entries


def _build_skills(raw: Any) -> list[CVEntry]:
    """Skills render as a single line, pipe separated (Harvard style)."""
    if isinstance(raw, dict):
        values = [str(v) for v in raw.values() if v not in (None, "", [], {})]
    else:
        values = [str(v) for v in _as_list(raw) if str(v).strip()]
    if not values:
        return []
    return [CVEntry(title=" | ".join(values))]


def _build_languages(raw: Any) -> list[CVEntry]:
    entries: list[CVEntry] = []
    for item in _as_list(raw):
        if isinstance(item, dict):
            name = _first_str(item, _LANGUAGE_KEYS)
            level = _first_str(item, _LEVEL_KEYS)
            consumed = set(_LANGUAGE_KEYS) | set(_LEVEL_KEYS)
            details = [
                f"{k}: {v}"
                for k, v in item.items()
                if k not in consumed and v not in (None, "", [], {})
            ]
            entries.append(CVEntry(title=name, subtitle=level, details=details))
        else:
            text = str(item).strip()
            if text:
                entries.append(CVEntry(title=text))
    return entries


def _build_bulleted(raw: Any) -> list[CVEntry]:
    """Sections that are bullet lists (achievements, programs)."""
    entries: list[CVEntry] = []
    for item in _as_list(raw):
        if isinstance(item, dict):
            title = _first_str(item, _TITLE_KEYS)
            company = _first_str(item, _META_KEYS)
            description = item.get("description")
            bullets = split_bullets(description) if isinstance(description, str) else []
            entries.append(CVEntry(title=title, company=company, bullets=bullets))
        else:
            text = str(item).strip()
            if text:
                entries.append(CVEntry(bullets=[text]))
    return entries


def build_document(structured: dict[str, Any] | None) -> CVDoc:
    """Build the format-agnostic document model from a structured CV.

    Args:
        structured: The ``users_cvs.structured`` payload or the
            ``cv_adaptations.adapted_cv_json`` payload. Both share the
            same shape (see ``app.llm.schemas.AdaptedCV``).

    Returns:
        The document model. Missing sections are simply absent — an
        export of a sparse CV is valid, not an error.
    """
    data = structured or {}
    doc = CVDoc(name=str(data.get("full_name") or "").strip())

    contact_parts = [
        str(data.get(key)).strip()
        for key in ("location", "email", "phone")
        if data.get(key) not in (None, "", [], {})
    ]
    # Enlaces (GitHub, portafolio, LinkedIn...): "Etiqueta: URL", o solo
    # la URL cuando no traen etiqueta. Vienen del CV fuente (copia
    # verbatim, como el resto de la identidad).
    for link in data.get("links") or []:
        if not isinstance(link, dict):
            continue
        url = str(link.get("url") or "").strip()
        label = str(link.get("label") or "").strip()
        if url and label:
            contact_parts.append(f"{label}: {url}")
        elif url:
            contact_parts.append(url)
    doc.contact = [part for part in contact_parts if part]

    summary = data.get("summary") or data.get("headline") or ""
    doc.summary = str(summary).strip()

    builders: list[tuple[str, str, list[CVEntry]]] = [
        ("education", HEADING_EDUCATION, _build_education(data.get("education"))),
        ("experience", HEADING_EXPERIENCE, _build_experience(data.get("experience"))),
        # Portafolio/proyectos: entradas tipo experiencia (título, labels
        # y bullets) que la adaptación separó de la experiencia laboral.
        # Esta es la ÚNICA sección que dibuja ``programs``: la antigua
        # sección PROGRAMAS leía la misma lista y el documento salía con
        # los proyectos duplicados.
        ("projects", HEADING_PROJECTS, _build_experience(data.get("programs"))),
        ("skills", HEADING_SKILLS, _build_skills(data.get("skills"))),
        (
            "achievements",
            HEADING_ACHIEVEMENTS,
            _build_bulleted(data.get("achievements")),
        ),
        ("languages", HEADING_LANGUAGES, _build_languages(data.get("languages"))),
    ]

    sections: list[tuple[str, str, list[CVEntry]]] = []
    for kind, heading, entries in builders:
        if entries:
            sections.append((kind, heading, entries))

    # Harvard order: the studies come before the experience.
    sections.sort(key=lambda item: SECTION_ORDER.index(item[0]))
    doc.sections = sections
    return doc


# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------

# A Unicode TTF gives a real bullet glyph and keeps non-Latin scripts
# intact. When none is available we fall back to Helvetica and use a
# hyphen as the bullet marker.
_UNICODE_FONT_CANDIDATES = (
    # Linux (Render / Debian / Ubuntu images)
    (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
    ),
    (
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
    ),
    # Windows
    (
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\ariali.ttf",
    ),
    (
        r"C:\Windows\Fonts\calibri.ttf",
        r"C:\Windows\Fonts\calibrib.ttf",
        r"C:\Windows\Fonts\calibrii.ttf",
    ),
    # macOS
    (
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Italic.ttf",
    ),
)

_FONT_CACHE: dict[str, str] | None = None


def _register_unicode_font() -> dict[str, str] | None:
    """Register a Unicode TTF if the machine has one.

    Returns:
        A mapping of logical font names (``regular``/``bold``/``italic``)
        to the registered reportlab font names, or ``None`` when no
        usable font file was found.
    """
    global _FONT_CACHE
    if _FONT_CACHE is not None:
        return _FONT_CACHE or None

    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    for regular, bold, italic in _UNICODE_FONT_CANDIDATES:
        if not (os.path.exists(regular) and os.path.exists(bold)):
            continue
        try:
            pdfmetrics.registerFont(TTFont("CvUni", regular))
            pdfmetrics.registerFont(TTFont("CvUni-Bold", bold))
            if os.path.exists(italic):
                pdfmetrics.registerFont(TTFont("CvUni-Italic", italic))
                pdfmetrics.registerFontFamily(
                    "CvUni", normal="CvUni", bold="CvUni-Bold", italic="CvUni-Italic"
                )
            else:
                pdfmetrics.registerFontFamily(
                    "CvUni", normal="CvUni", bold="CvUni-Bold", italic="CvUni", italicItalic="CvUni"
                )
        except Exception:  # pragma: no cover - depends on the machine
            continue
        _FONT_CACHE = {
            "regular": "CvUni",
            "bold": "CvUni-Bold",
            "italic": "CvUni-Italic" if os.path.exists(italic) else "CvUni",
        }
        return _FONT_CACHE

    _FONT_CACHE = {}
    return None


def _fonts() -> dict[str, str]:
    """The fonts used by the PDF renderer.

    A Unicode TTF when the machine has one (real bullet glyph, no
    character corruption); otherwise Helvetica with ASCII-safe text.
    """
    unicode_font = _register_unicode_font()
    if unicode_font:
        return unicode_font
    return {
        "regular": "Helvetica",
        "bold": "Helvetica-Bold",
        "italic": "Helvetica-Oblique",
    }


def _is_unicode_font() -> bool:
    """Whether the PDF renderer is using a Unicode-capable font."""
    return _register_unicode_font() is not None


# Characters that Helvetica cannot encode, mapped to safe equivalents.
# Only used when no Unicode font is available.
_FALLBACK_MAP = {
    "•": "-",
    "→": "->",
    "←": "<-",
    "⇒": "=>",
    "–": "-",
    "—": "-",
    "‘": "'",
    "’": "'",
    "“": '"',
    "”": '"',
    "…": "...",
    " ": " ",
    " ": " ",
    "": "",
    "﻿": "",
}


def _sanitize(text: str) -> str:
    """Make a string safe for the PDF font.

    With a Unicode font the text is kept as it is. With Helvetica every
    character has to fit in WinAnsi: the known typographic characters
    are mapped to ASCII equivalents and anything else outside Latin-1 is
    replaced instead of silently corrupting the document.
    """
    if _is_unicode_font():
        return text.replace("\x00", "")

    out: list[str] = []
    for char in text:
        if char in _FALLBACK_MAP:
            out.append(_FALLBACK_MAP[char])
            continue
        try:
            char.encode("cp1252")
            out.append(char)
            continue
        except UnicodeEncodeError:
            pass
        decomposed = unicodedata.normalize("NFKD", char)
        stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
        if stripped and all(ord(c) < 128 for c in stripped):
            out.append(stripped)
        else:
            out.append("?")
    return "".join(out)


# ---------------------------------------------------------------------------
# PDF rendering (Harvard layout)
# ---------------------------------------------------------------------------


def _pdf_paragraph(text: str, style: Any) -> Any:
    from reportlab.platypus import Paragraph

    return Paragraph(escape(_sanitize(text)), style)


def _header_line(left_html: str, right_text: str, style: Any, fonts: dict[str, str]) -> Any:
    """Build the flowable that draws a headline with right-aligned dates.

    A table would be the easy way to do it, but tables are exactly
    what ATS parsers handle worst: the content stream would carry a
    table structure. A custom flowable keeps the text a plain sequence
    — headline, then dates — which is both ATS-friendly and visually
    identical to the Harvard template.
    """
    from reportlab.platypus import Flowable

    class HeaderLine(Flowable):
        """Left-aligned headline with the dates flush right."""

        def __init__(self, left_html: str, right_text: str, style: Any, fonts: dict[str, str]):
            super().__init__()
            self.left_html = left_html
            self.right_text = right_text
            self.style = style
            self.fonts = fonts
            self._paragraph = None
            self._right_width = 0.0
            self._left_width = 0.0
            self._height = 0.0

        def _build(self, available_width: float) -> None:
            from reportlab.pdfbase import pdfmetrics
            from reportlab.platypus import Paragraph

            self._right_width = 0.0
            if self.right_text:
                self._right_width = (
                    pdfmetrics.stringWidth(
                        _sanitize(self.right_text),
                        self.fonts["regular"],
                        self.style.fontSize,
                    )
                    + 8
                )
            self._left_width = max(40.0, available_width - self._right_width)
            self._paragraph = Paragraph(self.left_html, self.style)
            _width, height = self._paragraph.wrap(self._left_width, 1000)
            self._height = max(height, self.style.fontSize + 2)

        def wrap(self, available_width, available_height):
            self._build(available_width)
            # ``self.width`` MUST be set here: ``draw`` uses it as the
            # right-hand edge for the dates. Reportlab does not assign it
            # for us, and without it the dates were drawn at x=0 — outside
            # the left margin, on top of the headline.
            self.width = available_width
            self.height = self._height
            return (available_width, self._height)

        def draw(self):
            paragraph = self._paragraph
            if paragraph is None:
                return
            paragraph.drawOn(self.canv, 0, 0)
            if self.right_text:
                self.canv.setFont(self.fonts["regular"], self.style.fontSize)
                self.canv.drawRightString(
                    self.width, self._height - self.style.fontSize, _sanitize(self.right_text)
                )

    return HeaderLine(left_html, right_text, style, fonts)


def _bullet_line(text: str, style: Any, fonts: dict[str, str]) -> Any:
    """Build the flowable that draws a bullet with a hanging indent.

    The bullet is a VECTOR CIRCLE, not a character. That matters twice:

    * visually it is a real round bullet, like the Harvard template;
    * text extraction stays clean. A "•" character written with an
      embedded font comes out of the parsers as ``(cid:127)`` or
      ``\\x7f``, and that garbage ends up in the text an ATS stores
      (see the honesty validator, which reads the same text). A drawn
      circle leaves the content stream with the bullet text only.
    """
    from reportlab.lib import colors
    from reportlab.platypus import Flowable, Paragraph

    class BulletLine(Flowable):
        """One bullet line: a filled circle plus the hanging text."""

        def __init__(self, text: str, style: Any, fonts: dict[str, str]):
            super().__init__()
            self.text = text
            self.style = style
            self.fonts = fonts
            self._paragraph = None
            self._height = 0.0

        def wrap(self, available_width, available_height):
            self.width = available_width
            self._paragraph = Paragraph(escape(_sanitize(self.text)), self.style)
            _width, height = self._paragraph.wrap(
                available_width - self.style.leftIndent, available_height
            )
            self._height = height
            return (available_width, height)

        def draw(self):
            if self._paragraph is None:
                return
            font_size = self.style.fontSize
            baseline = self._height - font_size
            self.canv.setFillColor(colors.black)
            self.canv.circle(
                self.style.bulletIndent + 3,
                baseline + 0.3 * font_size,
                max(1.2, font_size * 0.15),
                stroke=0,
                fill=1,
            )
            self._paragraph.drawOn(self.canv, self.style.leftIndent, 0)

    return BulletLine(text, style, fonts)


def render_pdf(doc: CVDoc) -> bytes:
    """Render the document model to PDF bytes, in the Harvard layout.

    Args:
        doc: Document model from :func:`build_document`.

    Returns:
        The PDF file content.
    """
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        HRFlowable,
        SimpleDocTemplate,
        Spacer,
    )

    fonts = _fonts()

    name_style = ParagraphStyle(
        "CvName",
        fontName=fonts["bold"],
        fontSize=16,
        leading=19,
        alignment=1,  # centered
        spaceAfter=2,
    )
    contact_style = ParagraphStyle(
        "CvContact",
        fontName=fonts["regular"],
        fontSize=9.5,
        leading=12,
        alignment=1,  # centered
        spaceAfter=2,
    )
    heading_style = ParagraphStyle(
        "CvHeading",
        fontName=fonts["bold"],
        fontSize=10.5,
        leading=13,
        spaceBefore=10,
        spaceAfter=3,
        textColor=colors.black,
    )
    entry_style = ParagraphStyle(
        "CvEntry",
        fontName=fonts["regular"],
        fontSize=9.5,
        leading=12.5,
        spaceAfter=1,
    )
    body_style = ParagraphStyle(
        "CvBody",
        fontName=fonts["regular"],
        fontSize=9.5,
        leading=12.5,
        spaceAfter=3,
    )
    italic_style = ParagraphStyle(
        "CvItalic",
        parent=body_style,
        fontName=fonts["italic"],
    )
    bullet_style = ParagraphStyle(
        "CvBullet",
        fontName=fonts["regular"],
        fontSize=9.5,
        leading=12.5,
        leftIndent=11,
        bulletIndent=1,
        spaceAfter=1,
    )

    buffer = io.BytesIO()
    doc_pdf = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
        title=doc.name or "CV",
        author=doc.name or "",
        subject="Curriculum vitae",
    )

    story: list[Any] = []

    # --- Header: name + contact line, centered.
    if doc.name:
        story.append(_pdf_paragraph(doc.name.upper(), name_style))
    if doc.contact:
        story.append(_pdf_paragraph(" • ".join(doc.contact), contact_style))
    if doc.name or doc.contact:
        story.append(Spacer(1, 6))

    # --- Professional profile.
    if doc.summary:
        story.append(_pdf_paragraph(HEADING_SUMMARY, heading_style))
        story.append(HRFlowable(width="100%", thickness=0.7, color=colors.black, spaceAfter=4))
        story.append(_pdf_paragraph(doc.summary, body_style))

    for kind, heading, entries in doc.sections:
        story.append(_pdf_paragraph(heading, heading_style))
        story.append(HRFlowable(width="100%", thickness=0.7, color=colors.black, spaceAfter=4))

        if kind == "skills":
            # One inline line, pipe separated (the Harvard template).
            story.append(_pdf_paragraph(entries[0].title, body_style))
            continue

        if kind == "languages":
            # Bulleted list, one line per language ("Español: Nativo").
            for entry in entries:
                label = entry.title
                if entry.subtitle:
                    label = f"{label}: {entry.subtitle}"
                if label:
                    story.append(_bullet_line(label, bullet_style, fonts))
                for detail in entry.details:
                    story.append(_bullet_line(detail, bullet_style, fonts))
            continue

        for entry in entries:
            if kind in ("experience", "projects"):
                # "Company – Role" in bold + italic, dates on the right.
                company = escape(_sanitize(entry.company))
                title = escape(_sanitize(entry.title))
                if company and title:
                    left = f"<b>{company}</b> &ndash; <i>{title}</i>"
                elif company:
                    left = f"<b>{company}</b>"
                else:
                    left = f"<b>{title}</b>" if title else ""
                story.append(_header_line(left, entry.dates, entry_style, fonts))
            elif kind == "education":
                title = escape(_sanitize(entry.title))
                story.append(_header_line(f"<b>{title}</b>", entry.dates, entry_style, fonts))
                if entry.subtitle:
                    # The institution goes in italics, under the degree.
                    story.append(_pdf_paragraph(entry.subtitle, italic_style))
            else:
                # Achievements / programs and anything else.
                if entry.company and entry.title:
                    left = (
                        f"<b>{escape(_sanitize(entry.company))}</b> &ndash; "
                        f"<i>{escape(_sanitize(entry.title))}</i>"
                    )
                elif entry.title:
                    left = f"<b>{escape(_sanitize(entry.title))}</b>"
                else:
                    left = ""
                if left:
                    story.append(_header_line(left, "", entry_style, fonts))
                elif entry.subtitle:
                    story.append(_pdf_paragraph(entry.subtitle, body_style))

            for bullet in entry.bullets:
                story.append(_bullet_line(bullet, bullet_style, fonts))
            for detail in entry.details:
                story.append(_pdf_paragraph(detail, body_style))

    if not story:
        story.append(_pdf_paragraph("—", body_style))

    doc_pdf.build(story)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# DOCX rendering (same Harvard layout)
# ---------------------------------------------------------------------------


def render_docx(doc: CVDoc) -> bytes:
    """Render the document model to DOCX (Word) bytes, Harvard layout.

    Args:
        doc: Document model from :func:`build_document`.

    Returns:
        The .docx file content.
    """
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt

    document = Document()

    # A4 with 2 cm margins, so the text column is exactly 17 cm — the
    # width the right tab stop (the dates) is placed at. The default
    # python-docx template is Letter with 3.175 cm margins (15.24 cm of
    # text), which would push the tab stop OUTSIDE the text area and make
    # Word wrap the date onto the next line.
    section = document.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(2)
    section.right_margin = Cm(2)
    section.top_margin = Cm(1.5)
    section.bottom_margin = Cm(1.5)
    text_width_cm = 21 - 2 - 2

    normal = document.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10)

    if doc.name:
        paragraph = document.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = paragraph.add_run(doc.name.upper())
        run.bold = True
        run.font.size = Pt(16)
        paragraph.paragraph_format.space_after = Pt(2)

    if doc.contact:
        paragraph = document.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = paragraph.add_run(" • ".join(doc.contact))
        run.font.size = Pt(9.5)
        paragraph.paragraph_format.space_after = Pt(2)

    def add_heading(text: str) -> None:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(text)
        run.bold = True
        run.font.size = Pt(10.5)
        paragraph.paragraph_format.space_before = Pt(10)
        paragraph.paragraph_format.space_after = Pt(2)

    def add_rule() -> None:
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_before = Pt(0)
        paragraph.paragraph_format.space_after = Pt(4)
        borders = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        bottom.set(qn("w:val"), "single")
        bottom.set(qn("w:sz"), "6")
        bottom.set(qn("w:space"), "1")
        bottom.set(qn("w:color"), "000000")
        borders.append(bottom)
        paragraph._p.get_or_add_pPr().append(borders)

    def add_right_tab(paragraph: Any, text: str) -> None:
        """Put ``text`` at a right tab stop of the paragraph.

        A tab stop keeps the dates on the same line as the headline
        (the Harvard look) without a table — the DOCX text order stays
        "headline, dates", which is what an ATS parser expects.
        """
        paragraph.paragraph_format.tab_stops.add_tab_stop(
            Cm(text_width_cm), WD_TAB_ALIGNMENT.RIGHT
        )
        run = paragraph.add_run(f"\t{text}")
        run.font.size = Pt(9.5)

    if doc.summary:
        add_heading(HEADING_SUMMARY)
        add_rule()
        paragraph = document.add_paragraph()
        paragraph.add_run(doc.summary).font.size = Pt(9.5)
        paragraph.paragraph_format.space_after = Pt(3)

    for kind, heading, entries in doc.sections:
        add_heading(heading)
        add_rule()

        if kind == "skills":
            paragraph = document.add_paragraph()
            paragraph.add_run(entries[0].title).font.size = Pt(9.5)
            paragraph.paragraph_format.space_after = Pt(3)
            continue

        if kind == "languages":
            # Bulleted list, one line per language ("Español: Nativo").
            for entry in entries:
                label = entry.title
                if entry.subtitle:
                    label = f"{label}: {entry.subtitle}"
                if label:
                    paragraph = document.add_paragraph(style="List Bullet")
                    paragraph.add_run(label).font.size = Pt(9.5)
                    paragraph.paragraph_format.space_after = Pt(1)
                for detail in entry.details:
                    paragraph = document.add_paragraph(style="List Bullet")
                    paragraph.add_run(detail).font.size = Pt(9.5)
                    paragraph.paragraph_format.space_after = Pt(1)
            continue

        for entry in entries:
            if kind in ("experience", "projects"):
                paragraph = document.add_paragraph()
                if entry.company:
                    run = paragraph.add_run(entry.company)
                    run.bold = True
                    run.font.size = Pt(9.5)
                    separator = paragraph.add_run(" – ")
                    separator.font.size = Pt(9.5)
                    role = paragraph.add_run(entry.title)
                    role.italic = True
                    role.font.size = Pt(9.5)
                elif entry.title:
                    run = paragraph.add_run(entry.title)
                    run.bold = True
                    run.font.size = Pt(9.5)
                if entry.dates:
                    add_right_tab(paragraph, entry.dates)
                paragraph.paragraph_format.space_after = Pt(1)
            elif kind == "education":
                paragraph = document.add_paragraph()
                run = paragraph.add_run(entry.title)
                run.bold = True
                run.font.size = Pt(9.5)
                if entry.dates:
                    add_right_tab(paragraph, entry.dates)
                paragraph.paragraph_format.space_after = Pt(1)
                if entry.subtitle:
                    sub = document.add_paragraph()
                    sub_run = sub.add_run(entry.subtitle)
                    sub_run.italic = True
                    sub_run.font.size = Pt(9.5)
                    sub.paragraph_format.space_after = Pt(2)
            else:
                if entry.company and entry.title:
                    paragraph = document.add_paragraph()
                    run = paragraph.add_run(entry.company)
                    run.bold = True
                    run.font.size = Pt(9.5)
                    separator = paragraph.add_run(" – ")
                    separator.font.size = Pt(9.5)
                    role = paragraph.add_run(entry.title)
                    role.italic = True
                    role.font.size = Pt(9.5)
                    paragraph.paragraph_format.space_after = Pt(1)
                elif entry.title:
                    paragraph = document.add_paragraph()
                    run = paragraph.add_run(entry.title)
                    run.bold = True
                    run.font.size = Pt(9.5)
                    paragraph.paragraph_format.space_after = Pt(1)
                if entry.subtitle:
                    sub = document.add_paragraph()
                    sub_run = sub.add_run(entry.subtitle)
                    sub_run.italic = True
                    sub_run.font.size = Pt(9.5)
                    sub.paragraph_format.space_after = Pt(2)

            for bullet in entry.bullets:
                paragraph = document.add_paragraph(style="List Bullet")
                paragraph.add_run(bullet).font.size = Pt(9.5)
                paragraph.paragraph_format.space_after = Pt(1)
            for detail in entry.details:
                paragraph = document.add_paragraph()
                paragraph.add_run(detail).font.size = Pt(9.5)
                paragraph.paragraph_format.space_after = Pt(2)

    if not doc.name and not doc.contact and not doc.sections:
        document.add_paragraph("—")

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def render(structured: dict[str, Any] | None, fmt: str) -> bytes:
    """Render a structured CV in the requested format.

    Args:
        structured: Structured CV payload.
        fmt: ``"pdf"`` or ``"docx"``.

    Returns:
        The rendered document bytes.

    Raises:
        ValueError: When ``fmt`` is not supported.
    """
    if fmt not in SUPPORTED_FORMATS:
        raise ValueError(f"unsupported format: {fmt!r}")
    doc = build_document(structured)
    if fmt == FORMAT_PDF:
        return render_pdf(doc)
    return render_docx(doc)


def slugify_name(name: str) -> str:
    """Turn a candidate name into a safe file stem.

    Args:
        name: Candidate's full name.

    Returns:
        An ASCII, lowercase, dash-separated stem (``"ana-torres"``). Falls
        back to ``"cv"`` when the name has no usable characters.
    """
    normalized = unicodedata.normalize("NFKD", name or "")
    ascii_form = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_form).strip("-").lower()
    return slug or "cv"


def build_filename(name: str, fmt: str, suffix: str = "") -> str:
    """Build the download file name for an export.

    Args:
        name: Candidate's full name.
        fmt: ``"pdf"`` or ``"docx"``.
        suffix: Optional marker (e.g. ``"adaptado"``.

    Returns:
        A file name such as ``"cv-ana-torres-adaptado.pdf"``.
    """
    stem = f"cv-{slugify_name(name)}"
    if suffix:
        stem = f"{stem}-{suffix}"
    return f"{stem}.{EXTENSIONS.get(fmt, 'pdf')}"

"""
Deterministic gap detection for the CV-completion chat.

The chat agent decides HOW to ask; this module decides WHAT is worth
asking about. It is deliberately deterministic and free: pure code over
the structured payload, no LLM call. Two families of gaps:

* structural — identity fields (email/phone/location), the professional
  summary, a thin skills list;
* quality — experience entries without dates, and entries whose bullets
  carry no number (the measurable-achievement track).

The vacancy-vs-CV track (skills the job requires that the CV does not
show) is NOT detected here: requirements live in free prose, and the
chat agent reads the JD itself when the user brings one. This module
only hands the agent the topics the code can prove are missing.

Output feeds the agent prompt as topics and nothing else: what the user
answers later becomes CV data through ``cv_patch.apply_patch``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# A skill list below this count reads as "thin" for a Harvard CV: the
# HABILIDADES line renders one pipe-joined line, and two entries give
# the adaptation almost nothing to work with.
THIN_SKILLS_COUNT = 3

# A bullet with no digit at all is unquantified ("Reduced latency" vs
# "Reduced latency 38%"). The measurable-achievement track asks for one.
_HAS_DIGIT_RE = re.compile(r"\d")


@dataclass(frozen=True)
class Gap:
    """One topic the chat agent should ask about.

    Attributes:
        kind: Stable machine key (``contact``, ``summary``, ``skills``,
            ``experience_dates``, ``experience_achievements``).
        detail: Human-readable context for the agent prompt (which
            fields, which entries).
    """

    kind: str
    detail: str


@dataclass
class GapReport:
    """The full gap picture of one CV.

    ``entries_needing_achievements`` carries the experience entries the
    measurable-achievement track should ask about, in the order they
    appear in the CV (most relevant first would need JD context the
    detector does not have).
    """

    gaps: list[Gap] = field(default_factory=list)
    entries_needing_achievements: list[dict] = field(default_factory=list)

    @property
    def has_gaps(self) -> bool:
        return bool(self.gaps)

    def topics_for_prompt(self) -> str:
        """Render the gaps as the topic list the agent prompt shows."""
        if not self.gaps:
            return "Ninguno: el CV cubre todos los temas estructurales."
        lines = [f"- {gap.kind}: {gap.detail}" for gap in self.gaps]
        return "\n".join(lines)


def detect_gaps(structured: dict | None) -> GapReport:
    """Detect what is missing or thin in a structured CV.

    Args:
        structured: The ``UserCV.structured`` payload (may be ``None``
            for a row that predates the column).

    Returns:
        A :class:`GapReport`; an empty report is a valid outcome — a
        complete CV gives the agent no structural topics, and with a JD
        the agent can still open the vacancy-requirements track on its
        own.
    """
    data = structured or {}
    gaps: list[Gap] = []
    report = GapReport(gaps=gaps)

    missing_contact = [
        label
        for key, label in (
            ("email", "email"),
            ("phone", "teléfono"),
            ("location", "ciudad"),
        )
        if not str(data.get(key) or "").strip()
    ]
    if missing_contact:
        gaps.append(
            Gap(
                kind="contact",
                detail=f"faltan: {', '.join(missing_contact)}",
            )
        )

    if not str(data.get("summary") or "").strip():
        gaps.append(
            Gap(
                kind="summary",
                detail="no hay perfil profesional (about me)",
            )
        )

    skills = data.get("skills") or []
    if len(skills) < THIN_SKILLS_COUNT:
        gaps.append(
            Gap(
                kind="skills",
                detail=f"solo {len(skills)} habilidades en el CV",
            )
        )

    experiences = data.get("experience") or []
    missing_dates: list[str] = []
    unquantified: list[dict] = []
    for exp in experiences:
        if not isinstance(exp, dict):
            continue
        title = str(exp.get("title") or "").strip()
        company = str(exp.get("company") or "").strip()
        label = title or company
        if not str(exp.get("dates") or "").strip():
            missing_dates.append(label or "(entrada sin título)")
        description = str(exp.get("description") or "")
        bullets = [line for line in description.splitlines() if line.strip()]
        has_number = any(_HAS_DIGIT_RE.search(line) for line in bullets)
        if not has_number:
            unquantified.append(
                {
                    "title": title,
                    "company": company,
                    "dates": str(exp.get("dates") or ""),
                }
            )
    if missing_dates:
        gaps.append(
            Gap(
                kind="experience_dates",
                detail="sin fechas: " + ", ".join(missing_dates),
            )
        )
    report.entries_needing_achievements = unquantified
    if unquantified:
        titles = [
            entry["title"] or entry["company"] or "(entrada sin título)"
            for entry in unquantified
        ]
        gaps.append(
            Gap(
                kind="experience_achievements",
                detail="logros sin cifras en: " + ", ".join(titles),
            )
        )

    return report

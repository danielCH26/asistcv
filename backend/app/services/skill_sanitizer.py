"""
Deterministic guard on the SHAPE of the ``skills`` list.

Why this module exists
----------------------
The honesty validator (``app.services.adaptation_validator``) checks that
every adapted skill traces back to a source skill, and it does so with a
BIDIRECTIONAL substring test: a skill passes when it equals a source
skill OR when it CONTAINS one. The bidirectionality is deliberate — it
is what lets ``"React"`` match a source skill ``"ReactJS"`` — but it
leaves a wide door open: ``"Desarrollo de APIs REST con Python"``
contains ``"Python"``, so the validator happily accepts it as a skill.

That is how an adapted CV ends up with the whole CV crammed into
HABILIDADES (the model "promotes" the experience bullets to skills) and
how the exporter ends up printing a wall of phrases instead of a list
of technologies.

What this module does
---------------------
It applies rules about FORMAT, never about truth:

* a skill is a NAME: at most ``MAX_SKILL_WORDS`` words, no line breaks,
  no sentence punctuation, no trailing colon, no metric;
* when the source skills are known, the adapted skill must be CONTAINED
  IN a source skill ("React" for "ReactJS"), never contain it.

Whether a skill is TRUE is still the validator's business
(``adaptation_validator``). This module only decides whether the string
is shaped like a skill.

The rules are deliberately conservative: a dropped skill is not lost,
it is replaced by the source list (see
``app.services.adaptation_payload.merge_source_identity``), so the
HABILIDADES section never disappears because of a filter.
"""
from __future__ import annotations

import re
from typing import Any

from app.services.adaptation_validator import normalize

# A skill is a name: "FastAPI", "Machine Learning", "CI/CD", "Scrum".
# Four words is enough for the longest real ones ("Microsoft SQL Server")
# and short enough to reject a bullet promoted to a skill.
MAX_SKILL_WORDS = 4

# Longest plausible skill name. The extractor uses the same order of
# magnitude (40 chars) for the source list.
MAX_SKILL_CHARS = 60

# Punctuation that ends a sentence or a clause: a skill never ends with
# one ("Node.js," / "Python." are artefacts of the source text).
_SENTENCE_END = ".,;:!?¡¿"

_DIGIT_RE = re.compile(r"\d")
_METRIC_RE = re.compile(r"[$€£¥%]|\b(?:usd|eur|cop|usd)\b")


def _words(text: str) -> list[str]:
    """Split a string into whitespace-separated words."""
    return text.split()


def is_skill_name(text: Any) -> bool:
    """Whether ``text`` is shaped like the name of a skill.

    Args:
        text: Candidate skill. Non-strings are rejected.

    Returns:
        ``True`` when the string can be rendered as a skill name in the
        HABILIDADES section, ``False`` when it is a phrase, a clause or
        a metric.

    Examples:
        >>> is_skill_name("FastAPI")
        True
        >>> is_skill_name("CI/CD")
        True
        >>> is_skill_name("Machine Learning")
        True
        >>> is_skill_name("Desarrollo de APIs REST con Python")
        False
        >>> is_skill_name("Reduccion de costos 40%")
        False
    """
    if not isinstance(text, str):
        return False
    candidate = text.strip()
    if not candidate:
        return False
    if len(candidate) > MAX_SKILL_CHARS:
        return False
    if any(char in candidate for char in "\n\r\t"):
        return False
    if candidate[-1] in _SENTENCE_END:
        return False
    words = _words(candidate)
    if not words or len(words) > MAX_SKILL_WORDS:
        return False
    # A metric is never a skill: "40%", "$3M", "2024". A version-like
    # token ("Python 3", "ISO 27001") is kept when the name is short.
    if _DIGIT_RE.search(candidate) and (len(words) > 2 or _METRIC_RE.search(candidate)):
        return False
    return True


def matches_source_skill(skill: str, source_skills: list[Any]) -> bool:
    """Whether ``skill`` is contained in (or equal to) a source skill.

    The direction matters: the honesty validator accepts a string that
    CONTAINS a source skill (that's how "ReactJS" survives a source
    "React"), and this helper accepts only the opposite direction — the
    adapted skill must fit INSIDE a source skill. That is what rejects
    "Desarrollo de APIs REST con Python" while keeping "React".

    Args:
        skill: The adapted skill name.
        source_skills: The source CV's skills.

    Returns:
        ``True`` when the skill traces back to a source skill.
    """
    needle = normalize(skill)
    if not needle:
        return False
    for source_skill in source_skills:
        hay = normalize(str(source_skill))
        if not hay:
            continue
        if needle == hay or needle in hay:
            return True
    return False


def equals_source_skill(skill: str, source_skills: list[Any]) -> bool:
    """Whether ``skill`` IS one of the source skills, word for word.

    A skill the candidate wrote in their own CV is their data, not the
    model's: it is kept even when it is longer than
    ``MAX_SKILL_WORDS`` ("Experiencia en gestión de proyectos" is a
    clumsy skill, but it is the candidate's clumsy skill). Only the
    entries the model invented or reshaped go through the format gate.
    """
    needle = normalize(skill)
    if not needle:
        return False
    for source_skill in source_skills:
        if normalize(str(source_skill)) == needle:
            return True
    return False


def sanitize_skills(
    skills: Any, *, source_skills: Any = None
) -> tuple[list[str], list[str]]:
    """Filter the adapted skills down to the ones shaped like skills.

    Args:
        skills: The skills list emitted by the model (or read from a
            stored row).
        source_skills: The source CV's skills. When provided, a skill
            that does not trace back to one of them is dropped as well.

    Returns:
        ``(kept, dropped)`` — the surviving skills (deduplicated, in
        order) and the ones that were removed.
    """
    if not isinstance(skills, (list, tuple)):
        return [], []

    known_source: list[Any] | None = None
    if isinstance(source_skills, (list, tuple)) and source_skills:
        # An empty list means "the source skills are not known", not "the
        # source has no skills": with no reference the format rule is the
        # only one that applies.
        known_source = list(source_skills)

    kept: list[str] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for raw in skills:
        if not isinstance(raw, str):
            dropped.append(str(raw))
            continue
        candidate = raw.strip()
        if not candidate:
            continue
        if known_source is not None and equals_source_skill(candidate, known_source):
            # The candidate's own skill: kept as it is.
            key = candidate.lower()
            if key not in seen:
                seen.add(key)
                kept.append(candidate)
            continue
        if not is_skill_name(candidate):
            dropped.append(candidate)
            continue
        if known_source is not None and not matches_source_skill(
            candidate, known_source
        ):
            dropped.append(candidate)
            continue
        key = candidate.lower()
        if key in seen:
            continue
        seen.add(key)
        kept.append(candidate)
    return kept, dropped


def guarded_skills(
    skills: Any, source_skills: Any = None
) -> tuple[list[str], list[str]]:
    """Return the skills to render, plus the ones that were dropped.

    When the model produced something that is not a skill (a phrase, a
    metric, a bullet), its list is not trustworthy as a whole: keeping
    only the survivors would silently delete the candidate's other
    skills from the HABILIDADES section. In that case the source list
    replaces it — the candidate's own skills are the honest floor.

    A clean list (nothing dropped) is kept as the model returned it: the
    model may legitimately narrow the list to what the vacancy asks for.

    Args:
        skills: The skills list emitted by the model.
        source_skills: The source CV's skills.

    Returns:
        ``(skills_to_render, dropped)``.
    """
    kept, dropped = sanitize_skills(skills, source_skills=source_skills)
    source_list = [
        skill
        for skill in (source_skills or [])
        if isinstance(skill, str) and skill.strip()
    ]
    if dropped and source_list:
        return list(source_list), dropped
    return kept, dropped

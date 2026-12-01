"""
Apply a chat-extracted patch to a structured CV.

The chat agent only EXTRACTS what the user declares; this module is
where the declaration becomes CV data. It is deliberately conservative:

* identity fields (email/phone/location) and the summary are set only
  when the patch carries a non-empty value — the user's answer is the
  source of truth, so an explicit value overwrites, and an absent one
  never blanks the CV;
* added skills are deduped case-insensitively against the existing list
  and capped (the exporter renders one pipe-joined line);
* experience notes append a bullet to the description of the entry the
  agent referenced. Matching is by normalized substring on title or
  company; a note that matches no entry is counted as skipped, never
  guessed onto an entry.

Everything appended here is user-declared truth, which is exactly what
the honesty validator expects the source CV to be: the adaptation
rewrites these words and the numeric rule finds the user's numbers in
the source bullets.
"""
from __future__ import annotations

import unicodedata
from typing import Any

# Caps. The agent prompt already asks for restraint; these are the hard
# stops so a runaway extraction cannot bloat the payload.
MAX_SKILLS = 30
MAX_SKILLS_PER_PATCH = 10
MAX_EXPERIENCE_NOTES = 10
MAX_SUMMARY_CHARS = 800
MAX_FIELD_CHARS = 200
MAX_BULLET_CHARS = 400


def _normalize(text: str) -> str:
    """Lowercase, strip accents and punctuation for entry matching."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = "".join(ch if ch.isalnum() else " " for ch in stripped.lower())
    return " ".join(cleaned.split())


def _clean(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    return text[:limit].strip()


def apply_patch(
    structured: dict[str, Any] | None, patch: dict[str, Any]
) -> tuple[dict[str, Any], int, int]:
    """Merge a chat patch into a structured CV.

    Args:
        structured: The current ``UserCV.structured`` payload. ``None``
            behaves as an empty CV.
        patch: The accumulated extraction (see the chat agent schema):
            ``email``, ``phone``, ``location``, ``summary``,
            ``skills_add`` (list) and ``experience_notes`` (list of
            ``{entry, bullet}``).

    Returns:
        ``(new_structured, applied, skipped)`` where ``applied`` counts
        the individual pieces of data written and ``skipped`` counts the
        pieces that could not be placed (an experience note whose entry
        matched nothing, a skill the CV already had).
    """
    data: dict[str, Any] = dict(structured or {})
    applied = 0
    skipped = 0

    for field_name in ("email", "phone", "location"):
        value = _clean(patch.get(field_name), MAX_FIELD_CHARS)
        if value:
            data[field_name] = value
            applied += 1

    summary = _clean(patch.get("summary"), MAX_SUMMARY_CHARS)
    if summary:
        data["summary"] = summary
        applied += 1

    skills = [str(skill).strip() for skill in (data.get("skills") or []) if str(skill).strip()]
    existing = {_normalize(skill) for skill in skills}
    for raw in (patch.get("skills_add") or [])[:MAX_SKILLS_PER_PATCH]:
        skill = _clean(raw, 40)
        if not skill:
            continue
        if _normalize(skill) in existing:
            skipped += 1
            continue
        if len(skills) >= MAX_SKILLS:
            skipped += 1
            continue
        skills.append(skill)
        existing.add(_normalize(skill))
        applied += 1
    if skills:
        data["skills"] = skills

    notes = (patch.get("experience_notes") or [])[:MAX_EXPERIENCE_NOTES]
    experiences = [
        dict(exp) for exp in (data.get("experience") or []) if isinstance(exp, dict)
    ]
    for note in notes:
        if not isinstance(note, dict):
            skipped += 1
            continue
        bullet = _clean(note.get("bullet"), MAX_BULLET_CHARS)
        entry_ref = _clean(note.get("entry"), MAX_FIELD_CHARS)
        if not bullet or not entry_ref:
            skipped += 1
            continue
        target = None
        ref = _normalize(entry_ref)
        for exp in experiences:
            hay = _normalize(f"{exp.get('title') or ''} {exp.get('company') or ''}")
            if not hay:
                continue
            if ref in hay or hay in ref:
                target = exp
                break
        if target is None:
            skipped += 1
            continue
        description = str(target.get("description") or "")
        lines = [line.strip() for line in description.splitlines() if line.strip()]
        if bullet in lines:
            skipped += 1
            continue
        lines.append(bullet)
        target["description"] = "\n".join(lines)
        applied += 1
    if experiences:
        data["experience"] = experiences

    return data, applied, skipped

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
  guessed onto an entry;
* a note that repeats a bullet already there is skipped, and a note that
  ENRICHES one (same achievement, with the numbers the user just gave)
  replaces it instead of piling a second almost identical line onto the
  CV.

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
# MAX_SKILLS was 30 and that cap SWALLOWED confirmed facts: a CV whose
# skill list was already full (30 entries, many of them fragments from the
# PDF split) rejected every new skill with a silent ``skipped``, and the
# user was told nothing while the chat had just said "anoto el uso diario
# de Claude y Cursor". A confirmed skill is the user's own truth and must
# always land; the exporter's skill guard already cleans the list for
# display, so the cap can be generous.
MAX_SKILLS = 60
MAX_SKILLS_PER_PATCH = 10
MAX_EXPERIENCE_NOTES = 10
MAX_LANGUAGES = 10
MAX_LANGUAGES_PER_PATCH = 5
MAX_SUMMARY_CHARS = 800
MAX_FIELD_CHARS = 200
MAX_BULLET_CHARS = 400

# Fraction of the old bullet's words that must survive in the new one for
# the new bullet to be considered "the same achievement, fuller". Below
# this the two bullets are different achievements and both stay.
_ENRICHMENT_COVERAGE = 0.75


def _normalize(text: str) -> str:
    """Lowercase, strip accents and punctuation for entry matching."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = "".join(ch if ch.isalnum() else " " for ch in stripped.lower())
    return " ".join(cleaned.split())


def _clean(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    return text[:limit].strip()


def _supersedes(existing: str, bullet: str) -> bool:
    """Whether the new bullet is the same achievement, but fuller.

    Two shapes count as the same achievement:

    * the same words plus more ("Redujo el tiempo de consolidacion de
      reportes" -> "Redujo el tiempo de consolidacion de reportes de 2 dias
      a 20 minutos"), where the new bullet contains every word of the old;
    * the same achievement written with other words ("Redujo el tiempo..."
      -> "Reduje el tiempo de consolidacion de reportes de 2 dias a 20
      minutos"), where the new bullet keeps most of the old words and adds
      new ones.

    In both cases the old line is replaced instead of piling a second
    almost identical line onto the CV. Nothing is lost: the new bullet says
    everything the old one said, plus more. The second shape needs the new
    bullet to be LONGER: a shorter bullet that drops words ("Redujo el
    tiempo de consolidacion") is not an upgrade and must not replace
    anything.
    """
    existing_tokens = set(_normalize(existing).split())
    new_tokens = set(_normalize(bullet).split())
    if not existing_tokens or not new_tokens:
        return False
    if existing_tokens < new_tokens:
        return True
    if len(new_tokens) <= len(existing_tokens):
        return False
    covered = len(existing_tokens & new_tokens) / len(existing_tokens)
    return covered >= _ENRICHMENT_COVERAGE


def _is_duplicate_bullet(bullet: str, lines: list[str]) -> bool:
    """Whether the bullet repeats one that is already in the description.

    The easy case is the exact repetition. A SHORTER version of the same
    bullet ("Reduje el tiempo de cierre 40%" inside "Reduje el tiempo de
    cierre 40% automatizando la conciliacion") is caught by token
    containment: every word of the new bullet already appears in an
    existing one, so the new bullet cannot say anything the CV does not
    already say.

    Two genuinely different achievements do not share their whole token
    set, so nothing real is dropped. The alternative (matching by the
    numeric claims) would be worse: two distinct achievements can share a
    magnitude ("reduje 40% el tiempo" and "aumente 40% los usuarios") and
    dropping one would lose a fact the user declared.
    """
    new_normalized = _normalize(bullet)
    new_tokens = set(new_normalized.split())
    if not new_tokens:
        return True
    for line in lines:
        existing_normalized = _normalize(line)
        if existing_normalized == new_normalized:
            return True
        existing_tokens = set(existing_normalized.split())
        if existing_tokens and new_tokens <= existing_tokens:
            return True
    return False


def apply_patch(
    structured: dict[str, Any] | None, patch: dict[str, Any]
) -> tuple[dict[str, Any], int, int]:
    """Merge a chat patch into a structured CV.

    Args:
        structured: The current ``UserCV.structured`` payload. ``None``
            behaves as an empty CV.
        patch: The accumulated extraction (see the chat agent schema):
            ``email``, ``phone``, ``location``, ``summary``,
            ``skills_add`` (list), ``experience_notes`` (list of
            ``{entry, bullet}``) and ``languages_add`` (list of
            ``{name, level}``).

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

    # Idiomas declarados ({name, level}). Un idioma nuevo se agrega; uno
    # que ya esta no se duplica: un nivel nuevo MEJORA la entrada (el
    # usuario acaba de declararlo, es la verdad mas reciente).
    languages: list[dict[str, Any]] = []
    for item in data.get("languages") or []:
        if isinstance(item, dict):
            languages.append(dict(item))
        elif str(item).strip():
            languages.append({"name": str(item).strip()})
    known_languages = {
        _normalize(str(item.get("name") or "")): item for item in languages
    }
    for item in (patch.get("languages_add") or [])[:MAX_LANGUAGES_PER_PATCH]:
        if not isinstance(item, dict):
            skipped += 1
            continue
        name = _clean(item.get("name"), 40)
        level = _clean(item.get("level"), 40)
        if not name:
            skipped += 1
            continue
        known = known_languages.get(_normalize(name))
        if known is not None:
            if level and known.get("level") != level:
                known["name"] = known.get("name") or name
                known["level"] = level
                applied += 1
            else:
                skipped += 1
            continue
        if len(languages) >= MAX_LANGUAGES:
            skipped += 1
            continue
        entry: dict[str, Any] = {"name": name}
        if level:
            entry["level"] = level
        languages.append(entry)
        known_languages[_normalize(name)] = entry
        applied += 1
    if languages:
        data["languages"] = languages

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
        if _is_duplicate_bullet(bullet, lines):
            skipped += 1
            continue
        # Un bullet nuevo puede ENRIQUECER uno que ya estaba: en ese caso se
        # reemplaza, porque dejar las dos versiones produce una CV con dos
        # renglones casi iguales.
        replaced = False
        for index, line in enumerate(lines):
            if _supersedes(line, bullet):
                lines[index] = bullet
                replaced = True
                break
        if not replaced:
            lines.append(bullet)
        target["description"] = "\n".join(lines)
        applied += 1
    if experiences:
        data["experience"] = experiences

    return data, applied, skipped

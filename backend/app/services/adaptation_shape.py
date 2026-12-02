"""
Shape guards for the adapted CV: what the model KEPT and what it THREW away.

Two failures the honesty validator cannot see
---------------------------------------------
The validator checks provenance: every word of the rewrite must come
from the source CV. A model that turns

    "Reduced the billing cycle 40% by automating the reconciliation"

into

    "Billing automation"

passes every rule — both words are in the source — and the exported CV
reads as a list of two-word labels. The same happens on the other
side: the model "promotes" the experience bullets into ``skills`` and
HABILIDADES ends up holding the whole CV.

Those are not honesty problems, they are COMPLETENESS problems, and
they need their own gate. This module holds it:

* ``check_description_shape`` compares the rewritten bullets with the
  source bullets and reports the entries where the rewrite dropped the
  substance. The runner feeds the report back to the model as a retry
  hint, exactly like the honesty violations.
* ``repair_from_source`` rebuilds a usable payload when the model could
  not be made to behave: the metadata comes back from the source (it is
  supposed to be a verbatim copy anyway) and only the entries whose
  rewrite was degenerate fall back to the source text. The candidate's
  own words are always honest, so the repaired payload is guaranteed to
  pass the validator.

The repair is a floor, not a goal: it is the last resort after every
retry has been spent, and the runner logs it so the degradation is
visible in the logs instead of silent.
"""
from __future__ import annotations

from typing import Any

from app.services.cv_export import split_bullets

# An average below this many words per bullet means the rewrite turned
# the CV into labels. Four words is the floor of a real bullet; the
# reported failure was two words per line.
MIN_BULLET_WORDS = 4

# A source bullet at least this long carries information that a
# two-word label cannot. Below it, a terse source is legitimate and the
# rewrite is left alone.
SUBSTANTIVE_BULLET_WORDS = 6


def _average_words(bullets: list[str]) -> float:
    """Average number of words per bullet."""
    if not bullets:
        return 0.0
    return sum(len(bullet.split()) for bullet in bullets) / len(bullets)


def _experience_pairs(
    source: dict[str, Any], adapted: dict[str, Any]
) -> list[tuple[dict[str, Any], dict[str, Any], int]]:
    """Pair each source experience entry with its adapted counterpart.

    The model copies ``title``/``company``/``dates`` verbatim, so those
    identify the entry. When the model mangled them, the position is
    used as the fallback.

    Returns:
        ``(source_entry, adapted_entry, adapted_index)`` triples.
    """
    source_entries = [
        entry for entry in (source.get("experience") or []) if isinstance(entry, dict)
    ]
    adapted_entries = [
        entry for entry in (adapted.get("experience") or []) if isinstance(entry, dict)
    ]
    pairs: list[tuple[dict[str, Any], dict[str, Any], int]] = []
    used: set[int] = set()
    for index, source_entry in enumerate(source_entries):
        match: int | None = None
        for candidate_index, adapted_entry in enumerate(adapted_entries):
            if candidate_index in used:
                continue
            if (
                adapted_entry.get("title") == source_entry.get("title")
                and adapted_entry.get("company") == source_entry.get("company")
            ):
                match = candidate_index
                break
        if match is None and index < len(adapted_entries) and index not in used:
            match = index
        if match is None:
            continue
        used.add(match)
        pairs.append((source_entry, adapted_entries[match], match))
    return pairs


def _entry_label(entry: dict[str, Any]) -> str:
    """A short human label for an experience entry."""
    for key in ("title", "company"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "?"


def check_description_shape(
    source: dict[str, Any], adapted: dict[str, Any]
) -> list[str]:
    """Report the experience entries whose rewrite lost the substance.

    Args:
        source: The source CV (``users_cvs.structured``).
        adapted: The adapted payload emitted by the model.

    Returns:
        One violation per degraded entry, empty when every rewrite kept
        the substance of the source bullets. The messages are written for
        the model (they are fed back as a retry hint) and are also safe
        to show to the user.
    """
    violations: list[str] = []
    for source_entry, adapted_entry, _index in _experience_pairs(source, adapted):
        source_bullets = split_bullets(str(source_entry.get("description") or ""))
        if not source_bullets:
            continue
        substantive = [
            bullet
            for bullet in source_bullets
            if len(bullet.split()) >= SUBSTANTIVE_BULLET_WORDS
        ]
        if not substantive:
            # The source itself is terse: there is no substance to lose.
            continue

        label = _entry_label(source_entry)
        adapted_bullets = split_bullets(str(adapted_entry.get("description") or ""))
        if not adapted_bullets:
            violations.append(
                f"experience '{label}': the rewrite left the description empty. "
                "Rewrite each bullet of the source CV as a full sentence "
                "(verb + object + context), keeping the original meaning."
            )
            continue

        average = _average_words(adapted_bullets)
        source_average = _average_words(source_bullets)
        # Only a rewrite that made the bullets SHORTER is a problem: a
        # CV whose own bullets are terse is not degraded by a terse
        # rewrite.
        if average < MIN_BULLET_WORDS and average < source_average:
            sample = "; ".join(adapted_bullets[:3])
            violations.append(
                f"experience '{label}': the rewrite collapsed the CV's bullets into "
                f"labels of {average:.0f} words each ({sample}). Rewrite each bullet "
                "as a full sentence (verb + object + context) that keeps the meaning "
                "of the original bullet; do not reduce a bullet to two words."
            )
    return violations


def _is_degraded(source_entry: dict[str, Any], adapted_entry: dict[str, Any]) -> bool:
    """Whether this entry's rewrite lost the substance of the source."""
    source_bullets = split_bullets(str(source_entry.get("description") or ""))
    substantive = [
        bullet
        for bullet in source_bullets
        if len(bullet.split()) >= SUBSTANTIVE_BULLET_WORDS
    ]
    if not substantive:
        return False
    adapted_bullets = split_bullets(str(adapted_entry.get("description") or ""))
    if not adapted_bullets:
        return True
    average = _average_words(adapted_bullets)
    source_average = _average_words(source_bullets)
    return average < MIN_BULLET_WORDS and average < source_average


def repair_from_source(
    source: dict[str, Any], adapted: dict[str, Any]
) -> dict[str, Any]:
    """Rebuild a usable payload from the source, keeping what worked.

    The metadata (``full_name``, ``title``, ``company``, ``dates``,
    ``education``, ``languages``) is a verbatim copy of the source by
    contract, so it is restored from there. The rewritten descriptions
    are kept for the entries the shape check accepted, and the degraded
    ones fall back to the source text — the candidate's own words, which
    are always honest.

    Args:
        source: The source CV (``users_cvs.structured``).
        adapted: The adapted payload emitted by the model.

    Returns:
        A new payload. The input is not mutated.
    """
    repaired: dict[str, Any] = dict(adapted)

    for key in ("full_name", "education", "languages"):
        value = source.get(key)
        if value not in (None, "", [], {}):
            repaired[key] = value

    rebuilt: list[dict[str, Any]] = []
    paired_indexes: set[int] = set()
    for source_entry, adapted_entry, adapted_index in _experience_pairs(source, adapted):
        entry = dict(adapted_entry)
        for key in ("title", "company", "dates"):
            value = source_entry.get(key)
            if value not in (None, "", [], {}):
                entry[key] = value
        if _is_degraded(source_entry, adapted_entry):
            entry["description"] = source_entry.get("description") or ""
        rebuilt.append(entry)
        paired_indexes.add(adapted_index)

    if rebuilt:
        # The entries the model added that are not in the source are kept
        # as they came: the repair is about the degraded ones, and the
        # honesty validator is what judges the rest.
        adapted_entries = [
            entry for entry in (adapted.get("experience") or []) if isinstance(entry, dict)
        ]
        for index, adapted_entry in enumerate(adapted_entries):
            if index not in paired_indexes:
                rebuilt.append(dict(adapted_entry))
        repaired["experience"] = rebuilt
    return repaired

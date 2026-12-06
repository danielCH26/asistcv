"""
Identity merge between a source CV and its adapted payload.

The LLM contract (``app.llm.schemas.AdaptedCV``) only carries the fields
the model may rewrite (``experience[*].description``) or subset
(``skills``). The identity of the candidate — name, contact lines,
professional summary — never rounds trips through the model: it is
copied verbatim from the source CV, deterministically, after the honesty
validator accepted the rewrite. These fields are DATA (the validator
does not inspect them, and a verbatim copy of the source cannot violate
honesty), and delegating them to the model is how the exported Harvard
document used to lose its header block: no contact line, no PERFIL
PROFESIONAL, and the name reduced to whatever the model echoed back.

Two callers:

* the runner, right after the validator accepts, so what gets persisted
  in ``cv_adaptations.adapted_cv_json`` is a complete payload;
* the adaptation export endpoint, which merges over rows persisted
  BEFORE this merge existed (their JSON lacks the identity fields), so
  old adaptations export a complete Harvard document too.
"""
from __future__ import annotations

from typing import Any

# Fields copied verbatim from the source CV. The Harvard header block
# (name + contact line, including portfolio links) and the PERFIL
# PROFESIONAL paragraph are rendered from exactly these keys (see
# ``cv_export.build_document``).
_IDENTITY_FIELDS = ("full_name", "email", "phone", "location", "summary", "links")


def merge_source_identity(
    source: dict[str, Any] | None, adapted: dict[str, Any]
) -> dict[str, Any]:
    """Return ``adapted`` with the identity fields taken from ``source``.

    Args:
        source: The source CV structured payload
            (``users_cvs.structured``). ``None`` (CV deleted, or a
            legacy row without it) leaves ``adapted`` untouched.
        adapted: The adapted payload (validated LLM output). Mutated in
            place and returned for convenience.

    Returns:
        The adapted payload with the identity fields from the source. A
        source field that is ``None``/empty does not blank out the
        adapted one: there is nothing better to write than what the
        payload already carries.
    """
    if source:
        for field_name in _IDENTITY_FIELDS:
            value = source.get(field_name)
            if value not in (None, "", [], {}):
                adapted[field_name] = value

    # The skills list must trace back to the source (the validator
    # enforces it per item). When the model emptied it — the usual end
    # state of a strict retry after it paraphrased a skill name — the
    # HABILIDADES section disappears from the exported document. The
    # honest fallback is the source list verbatim: those are the
    # candidate's real skills, and copying them invents nothing.
    if not adapted.get("skills"):
        source_skills = (source or {}).get("skills") or []
        if source_skills:
            adapted["skills"] = list(source_skills)
    return adapted

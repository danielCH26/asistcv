"""
CV-completion chat endpoints (the pre-adaptation interview).

Two stateless endpoints per CV, both owner-only (JWT, never the service
API key — the same contract as the other ``/cvs`` routes):

* ``POST /cvs/{cv_id}/chat/next`` — one agent turn: deterministic gap
  detection + one JSON-mode LLM call decide the next question and
  extract whatever the user's last answer carried. The transcript lives
  on the client; the backend stores nothing.
* ``POST /cvs/{cv_id}/chat/apply`` — merges the accumulated patch into
  the CV's structured data (same write path as the structured editor:
  last_edited_at, content_version bump, embedding recalc), so the
  adaptation cache invalidates and the honesty validator treats the
  chat answers as source truth.
"""
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_current_user_required, get_db
from app.core.logging import get_logger
from app.db.models import UserCV
from app.llm.base import LLMProvider
from app.llm.factory import get_llm_provider
from app.services.cv_chat_agent import (
    MAX_MESSAGE_CHARS,
    MAX_TRANSCRIPT_MESSAGES,
    run_chat_turn,
)
from app.services.cv_patch import apply_patch

logger = get_logger("app.api.cv_chat")

router = APIRouter(prefix="/cvs", tags=["cv-chat"])


def get_chat_provider() -> LLMProvider:
    """The LLM provider for chat turns.

    A dependency (not a module constant) so tests can override it with
    ``app.dependency_overrides`` the same way they override auth.
    """
    return get_llm_provider()


# === Request / response schemas ===


class ChatMessageIn(BaseModel):
    role: Literal["agent", "user"]
    text: str = Field(default="", max_length=MAX_MESSAGE_CHARS)


class ChatPatchIn(BaseModel):
    """The patch the client accumulated across turns."""

    email: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    summary: str | None = Field(default=None, max_length=800)
    skills_add: list[str] = Field(default_factory=list, max_length=10)
    experience_notes: list[dict[str, Any]] = Field(
        default_factory=list, max_length=10
    )
    languages_add: list[dict[str, Any]] = Field(
        default_factory=list, max_length=5
    )
    # Requirements of the vacancy the user confirmed they do NOT have.
    # They are chat state (the agent does not ask twice and the closing
    # message lists them), not CV data, so they are not written to the CV.
    gaps_confirmed: list[str] = Field(default_factory=list, max_length=20)


class ChatNextRequest(BaseModel):
    jd_text: str = Field(default="", max_length=8000)
    # The client sends its whole transcript and a vacancy-driven interview
    # outgrows the window the agent needs (24): a real BairesDev-sized JD
    # produced a 30+ message interview and the old max_length=24 here
    # turned it into a 422 mid-conversation. The endpoint is the safety
    # net: accept a generous hard cap (abuse bound) and keep only the most
    # recent MAX_TRANSCRIPT_MESSAGES for the LLM turn.
    transcript: list[ChatMessageIn] = Field(default_factory=list, max_length=200)
    locale: Literal["es", "en"] = "es"
    # What the chat has already extracted (the accumulated patch). The
    # backend subtracts it from the pending topics so the agent does not
    # ask again for a fact the user already declared: the CV is only
    # written at the end of the interview, so without this the agent
    # would keep asking for the city it was told two turns ago.
    extracted: dict[str, Any] = Field(default_factory=dict)


class ChatNextResponse(BaseModel):
    reply: str
    question: str
    done: bool
    # The data extracted from the user's LAST answer. The chat is
    # stateless (transcript on the client), so the client accumulates
    # these and sends the total back on /apply. It is the user's own
    # declared data, safe to return to its owner.
    extracted: dict[str, Any]


class ChatApplyRequest(BaseModel):
    patch: ChatPatchIn


class ChatApplyResponse(BaseModel):
    structured: dict[str, Any]
    applied: int
    skipped: int


async def _resolve_cv(db: AsyncSession, cv_id: int, owner_user_id: int) -> UserCV:
    result = await db.execute(
        select(UserCV).where(
            UserCV.id == cv_id, UserCV.owner_user_id == owner_user_id
        )
    )
    cv = result.scalar_one_or_none()
    if cv is None:
        # 404, never 403: a 403 would confirm the CV exists to someone else.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="CV_NOT_FOUND"
        )
    return cv


@router.post("/{cv_id}/chat/next", response_model=ChatNextResponse)
async def chat_next(
    cv_id: int,
    request: ChatNextRequest,
    current_user: CurrentUser = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
    provider: LLMProvider = Depends(get_chat_provider),
) -> ChatNextResponse:
    """One agent turn: ack the user's answer, extract its data, ask the next question."""
    cv = await _resolve_cv(db, cv_id, current_user.id)

    jd_text = request.jd_text.strip()
    try:
        turn = await run_chat_turn(
            provider,
            structured=cv.structured or {},
            jd_text=jd_text,
            transcript=[
                message.model_dump()
                for message in request.transcript[-MAX_TRANSCRIPT_MESSAGES:]
            ],
            locale=request.locale,
            known=request.extracted or None,
        )
    except Exception as exc:  # noqa: BLE001 - provider errors are one bucket
        logger.warning(
            "cv_chat_turn_failed",
            cv_id=cv.id,
            owner_user_id=current_user.id,
            error=str(exc)[:200],
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="CHAT_LLM_ERROR",
        ) from exc

    return ChatNextResponse(
        reply=turn.reply,
        question=turn.question,
        done=turn.done,
        extracted=turn.extracted.model_dump(),
    )


@router.post("/{cv_id}/chat/apply", response_model=ChatApplyResponse)
async def chat_apply(
    cv_id: int,
    request: ChatApplyRequest,
    current_user: CurrentUser = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> ChatApplyResponse:
    """Merge the chat's extracted patch into the CV's structured data.

    Same write contract as the structured editor (PATCH /cvs/{id}): bump
    ``content_version`` in the same transaction so cached adaptations of
    the previous version stop being served, and recalculate the
    embedding the retrieval uses.
    """
    cv = await _resolve_cv(db, cv_id, current_user.id)

    new_structured, applied, skipped = apply_patch(
        cv.structured, request.patch.model_dump()
    )
    if applied == 0:
        # Nothing to write: don't churn content_version (it would
        # invalidate still-valid cached adaptations for no change).
        return ChatApplyResponse(
            structured=cv.structured or {}, applied=0, skipped=skipped
        )

    cv.structured = new_structured
    cv.last_edited_at = datetime.now(UTC)
    cv.content_version = (cv.content_version or 0) + 1

    # Same embedding refresh as PATCH /cvs/{cv_id} (R3): the retrieval
    # context and the match flow read the CV text, which just changed.
    from app.api.v1.cvs import recalc_embedding

    await recalc_embedding(cv, db)

    await db.commit()
    # No refresh: expire_on_commit=False keeps the instance current, and
    # re-reading after COMMIT would lose the transaction-scoped RLS GUC (#50).

    logger.info(
        "cv_chat_applied",
        cv_id=cv.id,
        owner_user_id=current_user.id,
        applied=applied,
        skipped=skipped,
    )
    return ChatApplyResponse(
        structured=cv.structured or {}, applied=applied, skipped=skipped
    )

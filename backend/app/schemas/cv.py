"""
Pydantic schemas for CV management endpoints.
"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class CVStructuredData(BaseModel):
    """Structured CV data from PDF extraction or editor."""

    # The editor round-trips the whole structured payload: it must not
    # silently drop the keys it does not know about (``summary``,
    # ``links``, and whatever the extractor adds next). Pydantic ignores
    # extra fields by default, and ``model_dump()`` is what the endpoint
    # persists, so an unknown key was dropped on every save — the GitHub
    # link and the professional profile never reached the database.
    model_config = ConfigDict(extra="allow")

    full_name: str
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    # PERFIL PROFESIONAL: the paragraph under the contact line.
    summary: str | None = None
    experience: list[dict] = Field(default_factory=list)
    education: list[dict] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    # The contract of the rest of the product (``AdaptedCV.languages``, the
    # extractor and the exporter) is a list of language NAMES, so that is
    # what the editor sends back. Legacy rows stored one dict per
    # language (``{"name": "English", "level": "C1"}``); those are still
    # accepted so an old CV can be re-saved from the editor.
    languages: list[str | dict] = Field(default_factory=list)
    # Portfolio links: ``[{"label": "GitHub", "url": "https://..."}]``.
    # The exporter paints them on the contact line.
    links: list[dict] = Field(default_factory=list)


class CVCreateRequest(BaseModel):
    """Request body for creating a CV from structured editor."""
    structured: CVStructuredData
    original_filename: str = Field(default="structured_cv.pdf")


class CVResponse(BaseModel):
    """CV response for list/detail endpoints."""
    id: int
    original_filename: str
    detected_locale: str | None = None
    created_at: datetime
    last_edited_at: datetime

    model_config = {"from_attributes": True}


class CVDetailResponse(CVResponse):
    """Detailed CV response with structured data."""
    structured: dict
    raw_text: str | None = None


class CVUpdateRequest(BaseModel):
    """Request body for updating CV structured data."""
    structured: CVStructuredData


class CVUploadResponse(BaseModel):
    """Response after successful CV upload."""
    cv_id: int
    original_filename: str
    detected_locale: str
    structured: dict
    parsed_at: datetime = Field(default_factory=datetime.utcnow)


class ErrorResponse(BaseModel):
    """Standard error response."""
    detail: str
    code: str | None = None

"""
Owner: AI Cover Letters (US-15)
Pydantic request/response shapes for /api/cover-letter-templates/* and
POST /api/jobs/{job_id}/cover-letter/generate.

The shape Gemini must answer with lives in services/cover_letter.py, next to
the prompt it belongs to. The letter sent with an application is part of
ApplicationCreate (schemas/application.py).
"""

import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from schemas.application import MAX_COVER_LETTER_CHARS


class CoverLetterTemplateOut(BaseModel):
    """One template in the list. The extracted text is left out on purpose:
    the list doesn't need it and it can be several thousand characters."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    filename: str
    is_primary: bool
    uploaded_at: datetime.datetime
    # False for older PDF/TXT templates: they stay listed, but must be
    # replaced with a .docx before they can be used.
    is_docx: bool


class CoverLetterTemplateUploadResponse(BaseModel):
    message: str
    template: CoverLetterTemplateOut


class CoverLetterTemplateRename(BaseModel):
    """Body of PATCH /api/cover-letter-templates/{id}."""

    # str_strip_whitespace trims BEFORE the length check, so "   " is rejected.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)


class CoverLetterGenerateRequest(BaseModel):
    """Body of POST /api/jobs/{job_id}/cover-letter/generate."""

    model_config = ConfigDict(extra="forbid")

    resume_id: int = Field(gt=0)
    # Left out = the user's primary template.
    template_id: int | None = Field(default=None, gt=0)
    # The user's date from their own clock (YYYY-MM-DD), for the letter's date.
    # The router ignores it if it's more than a day off the server's date.
    local_date: datetime.date | None = None


class CoverLetterParagraph(BaseModel):
    """One paragraph of the template's body (its slot id in services/docx_letter.py) and its text."""

    model_config = ConfigDict(extra="forbid")

    id: int = Field(ge=0)
    text: str = Field(max_length=MAX_COVER_LETTER_CHARS)


class CoverLetterGenerateOut(BaseModel):
    """Step 1, a draft only: nothing is saved until the user applies with it."""

    template_id: int
    # One entry per non-empty template paragraph; "" means it gets removed.
    # The frontend sends these back to /build.
    paragraphs: list[CoverLetterParagraph]
    # The same letter as plain text, for the user to review and edit.
    text: str
    # Things the user should fill in or check before sending
    # (the letter has a [bracketed placeholder] for each).
    missing_info: list[str]


class CoverLetterBuildRequest(BaseModel):
    """Body of POST /api/jobs/{job_id}/cover-letter/build (step 2)."""

    model_config = ConfigDict(extra="forbid")

    template_id: int = Field(gt=0)
    # What step 1 returned, so the confirmed text can be put back in place.
    paragraphs: list[CoverLetterParagraph] = Field(max_length=500)
    # The letter the user confirmed, possibly edited.
    text: str = Field(min_length=1, max_length=MAX_COVER_LETTER_CHARS)

    @field_validator("text")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("The cover letter can't be empty.")
        return value.strip()


class CoverLetterDraftOut(BaseModel):
    """A .docx made for one job (built or uploaded). Send draft_id when applying."""

    draft_id: int
    filename: str

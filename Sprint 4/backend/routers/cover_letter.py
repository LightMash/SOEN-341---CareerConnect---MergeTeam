"""
Owner: AI Cover Letters (US-15)
Routes (job seekers only, 403 for recruiters):
  POST   /api/cover-letter-templates/upload        upload a template (Word .docx only)
  GET    /api/cover-letter-templates/mine          list my templates, newest first
  PATCH  /api/cover-letter-templates/{id}          rename
  PUT    /api/cover-letter-templates/{id}          replace the file (keeps name + primary)
  POST   /api/cover-letter-templates/{id}/primary  make it the primary template
  GET    /api/cover-letter-templates/{id}/download
  DELETE /api/cover-letter-templates/{id}

  POST   /api/jobs/{job_id}/cover-letter/generate      step 1: AI text for one job (saves nothing)
  POST   /api/jobs/{job_id}/cover-letter/build         step 2: the confirmed text -> a .docx draft
  POST   /api/jobs/{job_id}/cover-letter/drafts/upload the user's own .docx instead
  GET    /api/cover-letter-drafts/{id}/file            a draft's .docx (its owner only)

Templates work like resumes (routers/resume.py): same ownership checks,
same "first one is primary" and "delete the primary -> newest becomes
primary" rules.

A letter is a copy of the user's own Word template where only the body text
changes (services/docx_letter.py), so the logo, header, fonts and spacing
stay theirs. Drafts are linked to the application when the user applies
(POST /api/applications, see routers/application.py); drafts that were
never sent are deleted after 24 hours.
"""

import datetime
import io
import os
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from database import get_db
from models import Application, CoverLetterDraft, CoverLetterTemplate, Job, Profile, User
from routers.application import _pick_resume
from routers.auth import get_current_user
from schemas import (
    CoverLetterBuildRequest,
    CoverLetterDraftOut,
    CoverLetterGenerateOut,
    CoverLetterGenerateRequest,
    CoverLetterParagraph,
    CoverLetterTemplateOut,
    CoverLetterTemplateRename,
    CoverLetterTemplateUploadResponse,
)
from services import cover_letter as cover_letter_service
from services.ai_client import AIServiceError
from services.docx_letter import DocxError, letter_text, read_slots, write_letter
from services.resume_parser import ResumeParseError, extract_text

router = APIRouter()

# Next to the resume uploads (backend/uploads/, already gitignored), in their own sub-folders.
_UPLOADS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "uploads")
UPLOAD_DIR = os.path.join(_UPLOADS, "cover_letters")
DRAFT_DIR = os.path.join(_UPLOADS, "cover_letter_drafts")

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# For downloading templates. Only .docx can be uploaded now, but older PDF
# and TXT templates are still listed and can be downloaded.
MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".docx": DOCX_TYPE,
    ".txt": "text/plain",
}

MAX_UPLOAD_MB = 2

# A cover letter is about one page. Anything much longer is probably the
# wrong file, and it would make every AI request slower and more expensive.
MAX_TEMPLATE_CHARS = 6000

# Drafts nobody applied with are deleted after this long.
DRAFT_MAX_AGE = datetime.timedelta(hours=24)

NO_TEMPLATE_MESSAGE = "Add a cover letter template in your Profile first."
NOT_DOCX_MESSAGE = "Cover letter templates must be Word (.docx) files."
NOT_DOCX_LETTER_MESSAGE = "Cover letters must be Word (.docx) files."
OLD_FORMAT_MESSAGE = "This template isn't a Word file. Replace it with a .docx to use it."
NO_TEXT_MESSAGE = "We couldn't find any text in this Word file."


def _require_job_seeker(current_user: User) -> None:
    if current_user.role != "job_seeker":
        raise HTTPException(status_code=403, detail="Only job seekers can use cover letter templates.")


def _default_name(filename: str) -> str:
    """'Software roles.docx' -> 'Software roles' (cut to fit the 100-character column)."""
    name = os.path.splitext(os.path.basename(filename or ""))[0].strip()
    return name[:100] or "Cover letter"


async def _read_docx_upload(file: UploadFile, not_docx_message: str) -> tuple[bytes, str]:
    """
    Shared by every .docx upload. Checks the extension, the size and that
    python-docx can really open it (a renamed PDF fails here). Returns
    (file bytes, the letter's plain text). 422 for anything wrong.
    """
    if not (file.filename or "").lower().endswith(".docx"):
        raise HTTPException(status_code=422, detail=not_docx_message)

    contents = await file.read()

    size_mb = len(contents) / (1024 * 1024)
    if size_mb > MAX_UPLOAD_MB:
        raise HTTPException(
            status_code=422,
            detail=f"File too large ({size_mb:.1f}MB). Max allowed is {MAX_UPLOAD_MB}MB.",
        )

    try:
        slots = read_slots(io.BytesIO(contents))
    except DocxError as exc:
        raise HTTPException(status_code=422, detail=not_docx_message) from exc

    text = letter_text(slots)
    if not text:
        raise HTTPException(status_code=422, detail=NO_TEXT_MESSAGE)
    return contents, text


def _check_template_length(text: str) -> None:
    if len(text) > MAX_TEMPLATE_CHARS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"This template is too long ({len(text):,} characters). "
                f"Keep it under {MAX_TEMPLATE_CHARS:,} characters."
            ),
        )


def _save_file(directory: str, contents: bytes) -> str:
    """Writes the file under a random name (never the user's own) and returns its path."""
    os.makedirs(directory, exist_ok=True)
    disk_path = os.path.join(directory, f"{uuid.uuid4()}.docx")
    with open(disk_path, "wb") as f:
        f.write(contents)
    return disk_path


def _remove_file(path: str) -> None:
    if os.path.exists(path):
        os.remove(path)


def _get_owned_template(template_id: int, current_user: User, db: Session) -> CoverLetterTemplate:
    """Shared lookup + ownership check (same as _get_owned_resume in routers/resume.py)."""
    template = db.query(CoverLetterTemplate).filter(CoverLetterTemplate.id == template_id).first()

    if not template:
        raise HTTPException(status_code=404, detail="Cover letter template not found.")

    if template.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="You don't have permission to access this template.")

    return template


@router.post("/cover-letter-templates/upload", response_model=CoverLetterTemplateUploadResponse)
async def upload_template(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Upload a Word template. The user's FIRST template automatically becomes primary."""
    _require_job_seeker(current_user)

    contents, text = await _read_docx_upload(file, NOT_DOCX_MESSAGE)
    _check_template_length(text)
    disk_path = _save_file(UPLOAD_DIR, contents)

    has_any = (
        db.query(CoverLetterTemplate.id).filter(CoverLetterTemplate.user_id == current_user.id).first()
        is not None
    )

    template = CoverLetterTemplate(
        user_id=current_user.id,
        name=_default_name(file.filename),
        filename=file.filename,
        filepath=disk_path,
        text=text,
        is_primary=not has_any,
    )
    db.add(template)
    db.commit()
    db.refresh(template)

    return CoverLetterTemplateUploadResponse(message="Template uploaded successfully", template=template)


@router.get("/cover-letter-templates/mine", response_model=list[CoverLetterTemplateOut])
def list_my_templates(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Newest first, by id so the order is stable (a replaced template keeps its id)."""
    _require_job_seeker(current_user)
    return (
        db.query(CoverLetterTemplate)
        .filter(CoverLetterTemplate.user_id == current_user.id)
        .order_by(CoverLetterTemplate.id.desc())
        .all()
    )


@router.patch("/cover-letter-templates/{template_id}", response_model=CoverLetterTemplateOut)
def rename_template(
    template_id: int,
    payload: CoverLetterTemplateRename,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Rename a template. The name is trimmed and must be 1-100 characters (checked by the schema)."""
    _require_job_seeker(current_user)
    template = _get_owned_template(template_id, current_user, db)
    template.name = payload.name
    db.commit()
    db.refresh(template)
    return template


@router.put("/cover-letter-templates/{template_id}", response_model=CoverLetterTemplateUploadResponse)
async def replace_template(
    template_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Swap the file behind a template (this is also how an old PDF/TXT template
    becomes usable). The name and primary flag stay. Same safe order as
    replace_resume: validate the new file first, commit, and only then delete
    the old file.
    """
    _require_job_seeker(current_user)
    template = _get_owned_template(template_id, current_user, db)

    contents, text = await _read_docx_upload(file, NOT_DOCX_MESSAGE)
    _check_template_length(text)
    new_path = _save_file(UPLOAD_DIR, contents)

    old_path = template.filepath
    template.filename = file.filename
    template.filepath = new_path
    template.text = text
    template.uploaded_at = datetime.datetime.utcnow()
    db.commit()
    db.refresh(template)

    _remove_file(old_path)

    return CoverLetterTemplateUploadResponse(message="Template replaced successfully", template=template)


@router.post("/cover-letter-templates/{template_id}/primary", response_model=CoverLetterTemplateOut)
def set_primary_template(
    template_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Exactly one primary per user: clear the flag everywhere, set it here, one commit."""
    _require_job_seeker(current_user)
    template = _get_owned_template(template_id, current_user, db)

    db.query(CoverLetterTemplate).filter(
        CoverLetterTemplate.user_id == current_user.id, CoverLetterTemplate.is_primary.is_(True)
    ).update({"is_primary": False})
    template.is_primary = True

    db.commit()
    db.refresh(template)
    return template


@router.get("/cover-letter-templates/{template_id}/download")
def download_template(
    template_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Streams the original file back, under the name it was uploaded with."""
    _require_job_seeker(current_user)
    template = _get_owned_template(template_id, current_user, db)

    if not os.path.exists(template.filepath):
        raise HTTPException(status_code=404, detail="File is missing from storage.")

    extension = os.path.splitext(template.filepath)[1].lower()
    media_type = MEDIA_TYPES.get(extension, "application/octet-stream")
    return FileResponse(path=template.filepath, filename=template.filename, media_type=media_type)


@router.delete("/cover-letter-templates/{template_id}")
def delete_template(
    template_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Remove a template and its file. Letters already sent with it stay (their
    template_id becomes NULL). If it was the primary, the newest remaining
    template becomes primary, same rule as resumes.
    """
    _require_job_seeker(current_user)
    template = _get_owned_template(template_id, current_user, db)
    was_primary = template.is_primary
    filepath = template.filepath

    db.delete(template)
    db.commit()

    _remove_file(filepath)

    if was_primary:
        newest = (
            db.query(CoverLetterTemplate)
            .filter(CoverLetterTemplate.user_id == current_user.id)
            .order_by(CoverLetterTemplate.id.desc())
            .first()
        )
        if newest:
            newest.is_primary = True
            db.commit()

    return {"message": "Template deleted successfully"}


# ---------------------------------------------------------------------------
# Writing a letter for one job
# ---------------------------------------------------------------------------
def _open_job_for_applying(job_id: int, current_user: User, db: Session) -> Job:
    """The job, if it is open and the user hasn't applied yet (404 / 409 otherwise)."""
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job or not job.is_open:
        raise HTTPException(status_code=404, detail="Job not found or no longer accepting applications.")

    already_applied = (
        db.query(Application.id)
        .filter(Application.job_id == job.id, Application.applicant_id == current_user.id)
        .first()
    )
    if already_applied:
        raise HTTPException(status_code=409, detail="You have already applied to this job.")
    return job


def _pick_template(template_id: int | None, current_user: User, db: Session) -> CoverLetterTemplate:
    """The template the user chose, or their primary one when they didn't choose."""
    if template_id is not None:
        return _get_owned_template(template_id, current_user, db)

    templates = db.query(CoverLetterTemplate).filter(CoverLetterTemplate.user_id == current_user.id)
    template = templates.filter(CoverLetterTemplate.is_primary.is_(True)).first()
    if template is None:
        # Shouldn't happen (there is always a primary when there are
        # templates), but fall back to the newest one rather than failing.
        template = templates.order_by(CoverLetterTemplate.id.desc()).first()
    if template is None:
        raise HTTPException(status_code=400, detail=NO_TEMPLATE_MESSAGE)
    return template


def _template_paragraphs(template: CoverLetterTemplate) -> list[tuple[int, str]]:
    """The template's non-empty body paragraphs as (slot id, text). 400 if it can't be used."""
    if not template.is_docx:
        raise HTTPException(status_code=400, detail=OLD_FORMAT_MESSAGE)
    if not os.path.exists(template.filepath):
        raise HTTPException(status_code=404, detail="The template file is missing from storage.")
    try:
        slots = read_slots(template.filepath)
    except DocxError as exc:
        raise HTTPException(status_code=400, detail=OLD_FORMAT_MESSAGE) from exc

    paragraphs = [(slot.id, slot.text) for slot in slots if slot.text.strip()]
    if not paragraphs:
        raise HTTPException(status_code=400, detail=NO_TEXT_MESSAGE)
    return paragraphs


def _read_resume_text(filepath: str) -> str | None:
    """The resume's text, or None when it can't be read (the letter then uses the profile only)."""
    if not os.path.exists(filepath):
        return None
    try:
        return extract_text(filepath)
    except ResumeParseError:
        return None


def _letter_date(local_date: datetime.date | None) -> datetime.date:
    """
    The date to put on the letter. The browser sends the user's own date
    (in Montreal at 9 p.m. it's already tomorrow in UTC). It's only trusted
    when it is at most 1 day away from the server's UTC date, since every
    real time zone is.
    """
    server_today = datetime.datetime.utcnow().date()
    if local_date is not None and abs((local_date - server_today).days) <= 1:
        return local_date
    return server_today


# A plain `def` on purpose (same as routers/resume_feedback.py): the Gemini
# call blocks for several seconds, and FastAPI runs plain `def` routes in a
# worker thread so the rest of the server keeps answering meanwhile.
@router.post("/jobs/{job_id}/cover-letter/generate", response_model=CoverLetterGenerateOut)
def generate_cover_letter(
    job_id: int,
    payload: CoverLetterGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Step 1: writes the letter's text for this job from one of the user's
    templates. SAVES NOTHING: the user reviews and edits the text first.
    Every check runs BEFORE the AI call, so a bad request never spends API quota.
    """
    _require_job_seeker(current_user)
    job = _open_job_for_applying(job_id, current_user, db)

    # Same ownership rules as applying (403 someone else's, 404 missing).
    resume = _pick_resume(payload.resume_id, current_user, db)
    template = _pick_template(payload.template_id, current_user, db)
    template_paragraphs = _template_paragraphs(template)

    profile = db.query(Profile).filter(Profile.user_id == current_user.id).first()
    recruiter_profile = db.query(Profile).filter(Profile.user_id == job.recruiter_id).first()
    resume_text = _read_resume_text(resume.filepath)

    try:
        paragraphs, missing_info = cover_letter_service.generate_cover_letter(
            template_paragraphs,
            job,
            current_user.full_name,
            profile,
            resume_text,
            _letter_date(payload.local_date),
            recruiter_profile,
        )
    except AIServiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return CoverLetterGenerateOut(
        template_id=template.id,
        paragraphs=[CoverLetterParagraph(id=pid, text=text) for pid, text in paragraphs],
        text=letter_text([text for _, text in paragraphs]),
        missing_info=missing_info,
    )


def _delete_expired_drafts(user_id: int, db: Session) -> list[str]:
    """
    Removes this user's drafts that were never sent and are over 24 hours
    old. Returns their file paths, to delete once the commit went through.
    """
    cutoff = datetime.datetime.utcnow() - DRAFT_MAX_AGE
    expired = (
        db.query(CoverLetterDraft)
        .filter(
            CoverLetterDraft.user_id == user_id,
            CoverLetterDraft.application_id.is_(None),
            CoverLetterDraft.created_at < cutoff,
        )
        .all()
    )
    paths = [draft.filepath for draft in expired]
    for draft in expired:
        db.delete(draft)
    return paths


def _save_draft(
    db: Session,
    current_user: User,
    job: Job,
    template_id: int | None,
    source: str,
    filename: str,
    contents: bytes,
    text: str,
) -> CoverLetterDraftOut:
    """Writes the .docx, stores its row, and cleans up the user's expired drafts in the same commit."""
    disk_path = _save_file(DRAFT_DIR, contents)
    old_paths = _delete_expired_drafts(current_user.id, db)

    draft = CoverLetterDraft(
        user_id=current_user.id,
        job_id=job.id,
        template_id=template_id,
        source=source,
        filename=filename[:255],
        filepath=disk_path,
        text=text,
    )
    db.add(draft)
    try:
        db.commit()
    except Exception:
        _remove_file(disk_path)
        raise
    db.refresh(draft)

    for path in old_paths:
        _remove_file(path)

    return CoverLetterDraftOut(draft_id=draft.id, filename=draft.filename)


# Plain `def` for the same reason as generate: it may call Gemini.
@router.post("/jobs/{job_id}/cover-letter/build", response_model=CoverLetterDraftOut)
def build_cover_letter(
    job_id: int,
    payload: CoverLetterBuildRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Step 2: puts the text the user confirmed into a copy of their Word
    template and saves it as a draft. `paragraphs` is what step 1 returned.
    """
    _require_job_seeker(current_user)
    job = _open_job_for_applying(job_id, current_user, db)
    template = _get_owned_template(payload.template_id, current_user, db)
    template_paragraphs = _template_paragraphs(template)

    # Step 1's paragraphs, limited to ids this template really has, in template order.
    sent = {}
    for paragraph in payload.paragraphs:
        sent.setdefault(paragraph.id, paragraph.text.strip())
    first_draft = [(pid, sent[pid]) for pid, _ in template_paragraphs if pid in sent]

    placed = cover_letter_service.fit_text(template_paragraphs, first_draft, payload.text)

    try:
        contents = write_letter(template.filepath, dict(placed))
    except DocxError as exc:
        raise HTTPException(status_code=400, detail=OLD_FORMAT_MESSAGE) from exc

    return _save_draft(
        db,
        current_user,
        job,
        template_id=template.id,
        source="generated",
        filename=f"Cover letter - {job.company}.docx",
        contents=contents,
        text=payload.text,
    )


@router.post("/jobs/{job_id}/cover-letter/drafts/upload", response_model=CoverLetterDraftOut)
async def upload_cover_letter_draft(
    job_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """The user's own .docx (edited in Word, or a different letter) to send instead of the built one."""
    _require_job_seeker(current_user)
    job = _open_job_for_applying(job_id, current_user, db)

    contents, text = await _read_docx_upload(file, NOT_DOCX_LETTER_MESSAGE)

    return _save_draft(
        db,
        current_user,
        job,
        template_id=None,
        source="uploaded",
        filename=os.path.basename(file.filename or "") or "Cover letter.docx",
        contents=contents,
        text=text,
    )


@router.get("/cover-letter-drafts/{draft_id}/file")
def download_cover_letter_draft(
    draft_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """A draft's .docx, for the preview and the Download button. Only its owner may see it."""
    draft = db.query(CoverLetterDraft).filter(CoverLetterDraft.id == draft_id).first()
    if not draft:
        raise HTTPException(status_code=404, detail="Cover letter not found.")
    if draft.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="You don't have permission to access this cover letter.")
    if not os.path.exists(draft.filepath):
        raise HTTPException(status_code=404, detail="File is missing from storage.")

    return FileResponse(path=draft.filepath, filename=draft.filename, media_type=DOCX_TYPE)

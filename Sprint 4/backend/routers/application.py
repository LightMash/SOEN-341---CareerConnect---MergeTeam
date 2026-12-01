"""
Owner: Job Application feature
Routes:
  POST  /api/applications                - Task 6.2: a job seeker applies to a job
  GET   /api/applications/mine           - the logged-in job seeker's applications + statuses
  GET   /api/jobs/{job_id}/applications  - backend: a recruiter's applicants for one posting
  PATCH /api/applications/{id}/status    - the posting's recruiter changes the status
  GET   /api/applications/{id}/history   - status timeline (applicant or recruiter)
  GET   /api/applications/{id}/resume    - recruiter downloads submitted resume
  GET   /api/applications/{id}/cover-letter - US-15: the cover letter sent with it
  GET   /api/applications/{id}/cover-letter/file - US-15: ...as the .docx that was sent
"""
 
import datetime
import os
 
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import func, literal_column
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
 
from database import get_db
from models import (
    Application,
    ApplicationCoverLetter,
    ApplicationStatusHistory,
    CoverLetterDraft,
    Job,
    Resume,
    User,
)
from models.application import APPLICATION_STATUSES
from routers.auth import get_current_user
from routers.resume import ALLOWED_CONTENT_TYPES
from schemas.application import ApplicationStatus
from schemas import (
    ApplicantOut,
    ApplicationCoverLetterOut,
    ApplicationCreate,
    ApplicationOut,
    ApplicationStatsOut,
    ApplicationSubmitResponse,
    PeriodCount,
    StatusChangeOut,
    StatusUpdate,
)
from services.docx_letter import DocxError, letter_text, read_slots
from services.notifications import notify_new_application, notify_status_change
 
router = APIRouter()
 
DUPLICATE_MESSAGE = "You have already applied to this job."
 
 
def _require_job_seeker(current_user: User) -> None:
    if current_user.role != "job_seeker":
        raise HTTPException(status_code=403, detail="Only job seekers can apply to jobs.")
 
 
def _pick_resume(resume_id: int | None, current_user: User, db: Session) -> Resume:
    """
    The resume to send with the application:
      - the one the job seeker selected, if they selected one (must be theirs)
      - otherwise their primary resume
    A job seeker with no resume at all cannot apply.
    """
    if resume_id is not None:
        resume = db.query(Resume).filter(Resume.id == resume_id).first()
        if not resume:
            raise HTTPException(status_code=404, detail="Resume not found.")
        if resume.user_id != current_user.id:
            # Same rule as routers/resume.py: you can't use someone else's resume.
            raise HTTPException(status_code=403, detail="You don't have permission to use this resume.")
        return resume
 
    resume = (
        db.query(Resume)
        .filter(Resume.user_id == current_user.id, Resume.is_primary.is_(True))
        .first()
    )
    if not resume:
        raise HTTPException(status_code=400, detail="Upload a resume before applying to jobs.")
    return resume
 
 
def _common_fields(application: Application) -> dict:
    # Built by hand because job_title / company / resume_filename come from
    # the related rows, not from the applications table itself.
    return dict(
        id=application.id,
        job_id=application.job_id,
        job_title=application.job.title,
        company=application.job.company,
        location=application.job.location,
        job_type=application.job.job_type,
        work_from=application.job.work_from,
        resume_id=application.resume_id,
        resume_filename=application.resume.filename if application.resume else None,
        status=application.status,
        applied_at=application.applied_at,
        updated_at=application.updated_at,
        # `cover_letter` comes from the backref in models/cover_letter.py.
        has_cover_letter=application.cover_letter is not None,
        # `cover_letter_draft` too: the .docx, missing for older text-only letters.
        has_cover_letter_file=application.cover_letter_draft is not None,
    )
 
 
def _to_out(application: Application) -> ApplicationOut:
    """The job seeker's view of their own application."""
    return ApplicationOut(**_common_fields(application))
 
 
def _to_applicant_out(application: Application) -> ApplicantOut:
    """The recruiter's view: the same fields plus who applied."""
    return ApplicantOut(
        **_common_fields(application),
        applicant_id=application.applicant_id,
        applicant_name=application.applicant.full_name,
        applicant_email=application.applicant.email,
    )
 
 
def _get_application(application_id: int, db: Session) -> Application:
    application = db.query(Application).filter(Application.id == application_id).first()
    if not application:
        raise HTTPException(status_code=404, detail="Application not found.")
    return application
 
 
def _is_posting_recruiter(application: Application, user: User) -> bool:
    """True only for the recruiter who posted the job this application is for."""
    return user.role == "recruiter" and application.job.recruiter_id == user.id


def _usable_draft(draft_id: int, job: Job, current_user: User, db: Session) -> CoverLetterDraft:
    """US-15: the cover letter draft must be the user's own, made for this job, and not sent yet."""
    draft = db.query(CoverLetterDraft).filter(CoverLetterDraft.id == draft_id).first()
    if not draft:
        raise HTTPException(status_code=404, detail="Cover letter not found.")
    if draft.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="You don't have permission to use this cover letter.")
    if draft.job_id != job.id:
        raise HTTPException(status_code=400, detail="This cover letter was made for a different job.")
    if draft.application_id is not None:
        raise HTTPException(status_code=400, detail="This cover letter was already sent with an application.")
    return draft


def _draft_text(draft: CoverLetterDraft) -> str:
    """The letter's plain text. An uploaded file is read again, in case it changed on disk."""
    if draft.source == "uploaded":
        try:
            text = letter_text(read_slots(draft.filepath))
        except (DocxError, OSError):
            text = ""
        if text:
            return text
    return draft.text
 
 
@router.post(
    "/applications",
    response_model=ApplicationSubmitResponse,
    status_code=status.HTTP_201_CREATED,
)
def submit_application(
    payload: ApplicationCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    POST /api/applications
    Checks, in order: job seeker? -> job exists? -> job open? -> already applied?
    -> valid resume? -> (US-15) usable cover letter draft? Then saves the
    application with status "Applied", and its cover letter if one was sent.
    """
    _require_job_seeker(current_user)
 
    job = db.query(Job).filter(Job.id == payload.job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    if not job.is_open:
        raise HTTPException(status_code=400, detail="This job is no longer accepting applications.")
 
    # early check so the user gets a clear message in the normal case
    already_applied = (
        db.query(Application.id)
        .filter(Application.job_id == job.id, Application.applicant_id == current_user.id)
        .first()
    )
    if already_applied:
        raise HTTPException(status_code=409, detail=DUPLICATE_MESSAGE)
 
    resume = _pick_resume(payload.resume_id, current_user, db)

    draft = None
    if payload.cover_letter is not None:
        draft = _usable_draft(payload.cover_letter.draft_id, job, current_user, db)

    application = Application(job_id=job.id, applicant_id=current_user.id, resume_id=resume.id)
    if draft is not None:
        # US-15: attached before the flush below, so the letter (and the
        # draft's link to this application) is saved in the SAME commit as
        # the application and its notification.
        application.cover_letter = ApplicationCoverLetter(template_id=draft.template_id, text=_draft_text(draft))
        application.cover_letter_draft = draft
    # First timeline entry: Saved in the SAME commit as the application
    # so there is never an application without its history
    application.history.append(
        ApplicationStatusHistory(old_status=None, new_status="Applied", changed_by=current_user.id)
    )
    db.add(application)
    try:
        # flush() sends the INSERT now (so a duplicate is caught here and the
        # application gets its id) without ending the transaction yet.
        db.flush()
        # US-09: tell the recruiter. Staged in the SAME commit as the
        # application, so one can't exist without the other.
        notify_new_application(db, application, job, current_user)
        db.commit()
    except IntegrityError as exc:
        # Two requests at the same moment (like a double-click) can both pass the check above
        db.rollback()
        raise HTTPException(status_code=409, detail=DUPLICATE_MESSAGE) from exc
    db.refresh(application)
 
    return ApplicationSubmitResponse(
        message="Application submitted successfully.",
        application=_to_out(application),
    )
 
 
@router.get("/applications/mine", response_model=list[ApplicationOut])
def list_my_applications(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """GET /api/applications/mine — every application the job seeker submitted, newest first."""
    _require_job_seeker(current_user)
    applications = (
        db.query(Application)
        # has_cover_letter(_file) without one query per row
        .options(selectinload(Application.cover_letter), selectinload(Application.cover_letter_draft))
        .filter(Application.applicant_id == current_user.id)
        .order_by(Application.id.desc())
        .all()
    )
    return [_to_out(a) for a in applications]
 
 
# ---------------------------------------------------------------------------
# Status tracking
# ---------------------------------------------------------------------------
@router.get("/jobs/{job_id}/applications", response_model=list[ApplicantOut])
def list_job_applications(
    job_id: int,
    status: ApplicationStatus | None = None,
    applied_from: datetime.date | None = None,
    applied_to: datetime.date | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    GET /api/jobs/{job_id}/applications — applicants for a recruiter's posting,
    oldest first. Optional filters: status, applied_from, applied_to (inclusive).
    Without filters, the response and ordering are unchanged.
    """
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    if current_user.role != "recruiter" or job.recruiter_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the recruiter who posted this job can see its applicants.")
 
    if applied_from is not None and applied_to is not None and applied_from > applied_to:
        raise HTTPException(status_code=400, detail="applied_from must be on or before applied_to.")
 
    query = (
        db.query(Application)
        # has_cover_letter(_file) without one query per row
        .options(selectinload(Application.cover_letter), selectinload(Application.cover_letter_draft))
        .filter(Application.job_id == job.id)
    )
    if status is not None:
        query = query.filter(Application.status == status)
    if applied_from is not None:
        query = query.filter(Application.applied_at >= datetime.datetime.combine(applied_from, datetime.time.min))
    if applied_to is not None:
        # Include every timestamp on the end date, including fractional seconds.
        # Using time.max also handles date.max without adding an overflowing day.
        query = query.filter(Application.applied_at <= datetime.datetime.combine(applied_to, datetime.time.max))
 
    applications = query.order_by(Application.id.asc()).all()
    return [_to_applicant_out(a) for a in applications]
 
 
@router.patch("/applications/{application_id}/status", response_model=ApplicantOut)
def update_application_status(
    application_id: int,
    payload: StatusUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    PATCH /api/applications/{id}/status  body: {"status": "Interview"}
 
    Restricted to the recruiter who posted the job: job seekers (including the
    applicant) and other recruiters get 403. An invalid status never reaches
    this function (StatusUpdate rejects it with 422).
 
    The status change and its history entry are saved in one commit.
    """
    application = _get_application(application_id, db)
    if not _is_posting_recruiter(application, current_user):
        raise HTTPException(
            status_code=403,
            detail="Only the recruiter who posted this job can update the application status.",
        )
 
    if payload.status == application.status:
        raise HTTPException(status_code=400, detail=f"Application is already '{application.status}'.")
 
    application.history.append(
        ApplicationStatusHistory(
            old_status=application.status,
            new_status=payload.status,
            changed_by=current_user.id,
        )
    )
    application.status = payload.status
    # US-09: tell the job seeker (an "interview invitation" when the new
    # status is Interview). Same commit as the status change itself.
    notify_status_change(db, application, payload.status)
    db.commit()
    db.refresh(application)
    return _to_applicant_out(application)
 
 
@router.get("/applications/{application_id}/history", response_model=list[StatusChangeOut])
def get_application_history(
    application_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    GET /api/applications/{id}/history: every status change with
    its timestamp, oldest first. Visible to the applicant and to the
    recruiter who posted the job; anyone else gets 403.
    """
    application = _get_application(application_id, db)
    is_applicant = application.applicant_id == current_user.id
    if not (is_applicant or _is_posting_recruiter(application, current_user)):
        raise HTTPException(status_code=403, detail="You don't have permission to view this application.")
 
    return application.history
 
 
# ---------------------------------------------------------------------------
# Recruiter access to an application's submitted resume (Task 4.5)
# ---------------------------------------------------------------------------
@router.get("/applications/{application_id}/resume")
def download_application_resume(
    application_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Download an application's resume only as the recruiter who owns its job."""
    application = _get_application(application_id, db)
    if not _is_posting_recruiter(application, current_user):
        raise HTTPException(
            status_code=403,
            detail="Only the recruiter who posted this job can view this applicant's resume.",
        )

    # Do not call download_resume(): its owner-only check must remain intact.
    resume = application.resume if application.resume_id is not None else None
    if resume is None or not os.path.isfile(resume.filepath):
        raise HTTPException(
            status_code=404,
            detail="This applicant’s resume is no longer available",
        )

    # Reuse the MIME mapping from routers/resume.py to match its FileResponse.
    extension = os.path.splitext(resume.filepath)[1]
    media_type = next(
        (content_type for content_type, ext in ALLOWED_CONTENT_TYPES.items() if ext == extension),
        "application/octet-stream",
    )
    return FileResponse(
        path=resume.filepath,
        filename=resume.filename,
        media_type=media_type,
    )


@router.get("/applications/{application_id}/cover-letter", response_model=ApplicationCoverLetterOut)
def get_application_cover_letter(
    application_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    US-15: the cover letter sent with an application. Same access rule as the
    history: only the applicant and the recruiter who posted the job.
    """
    application = _get_application(application_id, db)
    is_applicant = application.applicant_id == current_user.id
    if not (is_applicant or _is_posting_recruiter(application, current_user)):
        raise HTTPException(status_code=403, detail="You don't have permission to view this application.")

    if application.cover_letter is None:
        raise HTTPException(status_code=404, detail="No cover letter was sent with this application.")
    return application.cover_letter


@router.get("/applications/{application_id}/cover-letter/file")
def download_application_cover_letter(
    application_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    US-15: the cover letter as the Word file that was sent. Same access rule
    as the text view. 404 for applications sent without one, including the
    older text-only letters.
    """
    application = _get_application(application_id, db)
    is_applicant = application.applicant_id == current_user.id
    if not (is_applicant or _is_posting_recruiter(application, current_user)):
        raise HTTPException(status_code=403, detail="You don't have permission to view this application.")

    draft = application.cover_letter_draft
    if draft is None or not os.path.isfile(draft.filepath):
        raise HTTPException(status_code=404, detail="No cover letter file was sent with this application.")

    return FileResponse(
        path=draft.filepath,
        filename=f"Cover letter - {application.applicant.full_name}.docx",
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


# ---------------------------------------------------------------------------
# Dashboard statistics (US-08)
# ---------------------------------------------------------------------------
WEEKS_SHOWN = 10
MONTHS_SHOWN = 12
 
 
def _week_starts(today: datetime.date) -> list[datetime.date]:
    """Mondays of the last WEEKS_SHOWN weeks, oldest first, ending with this week's Monday."""
    this_monday = today - datetime.timedelta(days=today.weekday())
    return [this_monday - datetime.timedelta(weeks=i) for i in range(WEEKS_SHOWN - 1, -1, -1)]
 
 
def _month_starts(today: datetime.date) -> list[datetime.date]:
    """First day of each of the last MONTHS_SHOWN months, oldest first, ending with this month."""
    starts = []
    year, month = today.year, today.month
    for _ in range(MONTHS_SHOWN):
        starts.append(datetime.date(year, month, 1))
        # Step back one month, wrapping January -> December of the previous year
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return starts[::-1]
 
 
def _counts_by_period(
    db: Session, applicant_id: int, unit: str, starts: list[datetime.date]
) -> list[PeriodCount]:
    """
    Applications per week/month for one job seeker, one entry per period in
    `starts`. GROUP BY only returns periods that have rows, so the empty
    ones are filled with 0 afterwards.
    """
    # 'week' / 'month' is inlined as a SQL literal rather than sent as a bound
    # parameter: with a parameter, the SELECT and the GROUP BY would each get
    # their own placeholder, and Postgres would treat them as different
    # expressions ("must appear in the GROUP BY clause"). `unit` only ever
    # comes from this file, never from the request, so inlining is safe.
    period = func.date_trunc(literal_column(f"'{unit}'"), Application.applied_at)
    window_start = datetime.datetime.combine(starts[0], datetime.time.min)
 
    rows = (
        db.query(period, func.count(Application.id))
        .filter(Application.applicant_id == applicant_id, Application.applied_at >= window_start)
        .group_by(period)
        .all()
    )
    # date_trunc returns a timestamp (midnight); key by its date to match `starts`
    found = {period_start.date(): count for period_start, count in rows}
    return [PeriodCount(period_start=s, count=found.get(s, 0)) for s in starts]
 
 
@router.get("/applications/mine/stats", response_model=ApplicationStatsOut)
def my_application_stats(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    GET /api/applications/mine/stats — numbers for the application history
    dashboard, computed from the existing columns (no stored counters):
      - total and per-status counts over all of the job seeker's applications
      - applications submitted per week (last 10) and per month (last 12)
 
    Must stay above any future GET /applications/{id} route, or "mine"
    would be parsed as an id.
    """
    _require_job_seeker(current_user)
 
    rows = (
        db.query(Application.status, func.count(Application.id))
        .filter(Application.applicant_id == current_user.id)
        .group_by(Application.status)
        .all()
    )
    # Seed every status with 0 so the frontend always gets all five keys in pipeline order
    by_status = {s: 0 for s in APPLICATION_STATUSES}
    by_status.update(dict(rows))
 
    # applied_at is stored as naive UTC (utcnow), so "today" is in UTC too,
    # keeping the buckets and the window boundaries consistent
    today = datetime.datetime.utcnow().date()
 
    return ApplicationStatsOut(
        total=sum(by_status.values()),
        by_status=by_status,
        weekly=_counts_by_period(db, current_user.id, "week", _week_starts(today)),
        monthly=_counts_by_period(db, current_user.id, "month", _month_starts(today)),
    )
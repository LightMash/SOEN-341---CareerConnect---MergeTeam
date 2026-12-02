"""US-10: save, unsave, and list a job seeker's favourite postings."""

import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ConfigDict
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from database import get_db
from models import Job, SavedJob, User
from routers.auth import get_current_user
from schemas import JobOut

router = APIRouter()


class SavedJobOut(JobOut):
    """The full posting, including closed jobs, with the date it was saved."""

    model_config = ConfigDict(from_attributes=True)

    saved_at: datetime.datetime


def _require_job_seeker(current_user: User) -> None:
    if current_user.role != "job_seeker":
        raise HTTPException(status_code=403, detail="Only job seekers can manage saved jobs.")


def _to_out(saved: SavedJob) -> SavedJobOut:
    return SavedJobOut(**JobOut.model_validate(saved.job).model_dump(), saved_at=saved.saved_at)


@router.post("/jobs/{job_id}/save", response_model=SavedJobOut)
def save_job(
    job_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Idempotently save an open posting. An existing favourite remains valid if closed."""
    _require_job_seeker(current_user)

    job = db.query(Job).filter(Job.id == job_id).first()
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")

    existing = (
        db.query(SavedJob)
        .filter(SavedJob.user_id == current_user.id, SavedJob.job_id == job_id)
        .first()
    )
    if existing is not None:
        return _to_out(existing)

    if not job.is_open:
        raise HTTPException(status_code=400, detail="Closed jobs cannot be newly saved.")

    # The composite unique constraint + ON CONFLICT avoid duplicate saves even
    # when two requests arrive simultaneously. PostgreSQL is this project's DB.
    stmt = (
        insert(SavedJob)
        .values(user_id=current_user.id, job_id=job_id)
        .on_conflict_do_nothing(constraint="uq_saved_jobs_user_job")
    )
    db.execute(stmt)
    db.commit()

    saved = (
        db.query(SavedJob)
        .filter(SavedJob.user_id == current_user.id, SavedJob.job_id == job_id)
        .one()
    )
    return _to_out(saved)


@router.delete("/jobs/{job_id}/save")
def unsave_job(
    job_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Unsave an open or closed posting; return 404 if not in this user's list."""
    _require_job_seeker(current_user)
    job = db.query(Job).filter(Job.id == job_id).first()
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")

    saved = (
        db.query(SavedJob)
        .filter(SavedJob.user_id == current_user.id, SavedJob.job_id == job_id)
        .first()
    )
    if saved is None:
        raise HTTPException(status_code=404, detail="Job is not saved.")

    db.delete(saved)
    db.commit()
    return {"message": "Job removed from saved jobs."}


@router.get("/saved-jobs", response_model=list[SavedJobOut])
def list_saved_jobs(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List this job seeker's saved postings, including closed ones, newest first."""
    _require_job_seeker(current_user)
    saved = (
        db.query(SavedJob)
        .filter(SavedJob.user_id == current_user.id)
        .order_by(SavedJob.saved_at.desc(), SavedJob.id.desc())
        .all()
    )
    return [_to_out(row) for row in saved]
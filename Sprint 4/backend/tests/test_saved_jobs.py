"""US-10 saved jobs tests; shared conftest.py enforces a local PostgreSQL database."""

import datetime

import pytest

from database import SessionLocal
from models import Job, SavedJob, User


@pytest.fixture
def recruiter(make_user):
    return make_user(role="recruiter", full_name="Rita Recruiter")


@pytest.fixture
def job_factory(recruiter):
    def create_job(title="Junior Developer", is_open=True):
        db = SessionLocal()
        try:
            job = Job(recruiter_id=recruiter.id, title=title, company="Acme", is_open=is_open)
            db.add(job)
            db.commit()
            return job.id
        finally:
            db.close()

    return create_job


def _save(client, user, job_id):
    return client.post(f"/api/jobs/{job_id}/save", headers=user.headers)


def _unsave(client, user, job_id):
    return client.delete(f"/api/jobs/{job_id}/save", headers=user.headers)


def _list(client, user):
    return client.get("/api/saved-jobs", headers=user.headers)


def test_save_job_returns_full_job_and_saved_at(client, user, job_factory):
    job_id = job_factory()
    response = _save(client, user, job_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == job_id
    assert body["title"] == "Junior Developer"
    assert body["company"] == "Acme"
    assert body["is_open"] is True
    assert body["saved_at"]
    assert "description" in body and "created_at" in body and "job_type" in body
    assert [entry["id"] for entry in _list(client, user).json()] == [job_id]


def test_saving_twice_is_idempotent(client, user, job_factory):
    job_id = job_factory()
    first = _save(client, user, job_id)
    second = _save(client, user, job_id)
    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert len(_list(client, user).json()) == 1


def test_unsave_removes_job(client, user, job_factory):
    job_id = job_factory()
    assert _save(client, user, job_id).status_code == 200
    assert _unsave(client, user, job_id).status_code == 200
    assert _list(client, user).json() == []


def test_unsave_not_saved_returns_404(client, user, job_factory):
    assert _unsave(client, user, job_factory()).status_code == 404


def test_saved_jobs_newest_first(client, user, job_factory):
    first_id = job_factory("First")
    second_id = job_factory("Second")
    assert _save(client, user, first_id).status_code == 200
    assert _save(client, user, second_id).status_code == 200
    # Make timestamps deterministic instead of depending on clock resolution.
    db = SessionLocal()
    try:
        first = db.query(SavedJob).filter_by(user_id=user.id, job_id=first_id).one()
        second = db.query(SavedJob).filter_by(user_id=user.id, job_id=second_id).one()
        first.saved_at = datetime.datetime(2026, 2, 1, 12, 0)
        second.saved_at = datetime.datetime(2026, 2, 2, 12, 0)
        db.commit()
    finally:
        db.close()
    assert [row["id"] for row in _list(client, user).json()] == [second_id, first_id]


def test_cannot_newly_save_closed_job(client, user, job_factory):
    job_id = job_factory(is_open=False)
    response = _save(client, user, job_id)
    assert response.status_code == 400
    assert _list(client, user).json() == []


def test_existing_saved_job_can_be_listed_resaved_and_unsaved_when_closed(client, user, recruiter, job_factory):
    job_id = job_factory()
    first = _save(client, user, job_id)
    assert first.status_code == 200
    closed = client.post(f"/api/jobs/{job_id}/close", headers=recruiter.headers)
    assert closed.status_code == 200, closed.text
    [saved] = _list(client, user).json()
    assert saved["id"] == job_id and saved["is_open"] is False
    again = _save(client, user, job_id)
    assert again.status_code == 200 and again.json()["saved_at"] == first.json()["saved_at"]
    assert _unsave(client, user, job_id).status_code == 200
    assert _list(client, user).json() == []
    assert _save(client, user, job_id).status_code == 400


@pytest.mark.parametrize("method,path", [
    ("POST", "/jobs/{job_id}/save"),
    ("DELETE", "/jobs/{job_id}/save"),
    ("GET", "/saved-jobs"),
])
def test_recruiter_gets_403(client, recruiter, job_factory, method, path):
    job_id = job_factory()
    endpoint = f"/api{path.format(job_id=job_id)}"
    assert client.request(method, endpoint, headers=recruiter.headers).status_code == 403


@pytest.mark.parametrize("method,path", [
    ("POST", "/jobs/{job_id}/save"),
    ("DELETE", "/jobs/{job_id}/save"),
    ("GET", "/saved-jobs"),
])
def test_no_token_gets_401(client, job_factory, method, path):
    job_id = job_factory()
    endpoint = f"/api{path.format(job_id=job_id)}"
    assert client.request(method, endpoint).status_code == 401


@pytest.mark.parametrize("method", ["POST", "DELETE"])
def test_missing_job_gets_404(client, user, method):
    assert client.request(method, "/api/jobs/999999999/save", headers=user.headers).status_code == 404


def test_saved_jobs_are_private_per_user(client, user, make_user, job_factory):
    other_user = make_user(role="job_seeker")
    job_id = job_factory()
    assert _save(client, user, job_id).status_code == 200
    assert _list(client, other_user).json() == []
    assert _unsave(client, other_user, job_id).status_code == 404
    assert [row["id"] for row in _list(client, user).json()] == [job_id]


def test_deleting_job_cascades_saved_row(client, user, recruiter, job_factory):
    job_id = job_factory()
    assert _save(client, user, job_id).status_code == 200
    response = client.delete(f"/api/jobs/{job_id}", headers=recruiter.headers)
    assert response.status_code == 200, response.text
    assert _list(client, user).json() == []


def test_deleting_user_cascades_saved_row(client, user, job_factory):
    job_id = job_factory()
    assert _save(client, user, job_id).status_code == 200
    db = SessionLocal()
    try:
        db.delete(db.query(User).filter(User.id == user.id).one())
        db.commit()
        assert db.query(SavedJob).filter(SavedJob.job_id == job_id).count() == 0
    finally:
        db.close()
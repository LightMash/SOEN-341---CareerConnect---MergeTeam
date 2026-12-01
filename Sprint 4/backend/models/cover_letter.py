"""
Owner: AI Cover Letters (US-15)

NEW tables only (no columns are added to existing ones, so
Base.metadata.create_all() is enough on Supabase, no ALTER TABLE needed):

  cover_letter_templates     a job seeker's uploaded templates (several per
                             user, one of them primary, like resumes)
  application_cover_letters  the letter that was actually sent with one
                             application (at most one per application)
  cover_letter_drafts        the .docx built (or uploaded) for one job before
                             applying; linked to the application once sent
"""

import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import backref, relationship

from database import Base


class CoverLetterTemplate(Base):
    __tablename__ = "cover_letter_templates"

    id = Column(Integer, primary_key=True, index=True)

    # Deleting the user deletes their templates too.
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    # What the user sees in the list. Defaults to the filename without its
    # extension, and unlike resumes it can be renamed.
    name = Column(String(100), nullable=False)

    # Original uploaded name (display / download only) and the real location
    # on disk, same split as the resumes table.
    filename = Column(String(255), nullable=False)
    filepath = Column(Text, nullable=False)

    # Extracted once at upload (and again on replace). This is what the AI
    # reads, so generating a letter never has to re-parse the file.
    text = Column(Text, nullable=False)

    # At most one primary per user, enforced in routers/cover_letter.py
    # (same approach as Resume.is_primary).
    is_primary = Column(Boolean, nullable=False, default=False)

    uploaded_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)

    @property
    def is_docx(self) -> bool:
        """Only Word templates can be filled in. Older PDF/TXT ones stay listed until replaced."""
        return self.filepath.lower().endswith(".docx")


class ApplicationCoverLetter(Base):
    """The final (possibly edited) letter the job seeker sent with an application."""

    __tablename__ = "application_cover_letters"

    id = Column(Integer, primary_key=True, index=True)

    # unique=True: one letter per application. CASCADE: deleting the
    # application (e.g. when its job posting is deleted) removes the letter.
    application_id = Column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, unique=True
    )

    # Which template it was written from. SET NULL so the user can still
    # delete a template they already applied with; the sent letter stays.
    template_id = Column(
        Integer, ForeignKey("cover_letter_templates.id", ondelete="SET NULL"), nullable=True
    )

    text = Column(Text, nullable=False)

    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)

    # backref adds `application.cover_letter` (None when no letter was sent)
    # without editing models/application.py. passive_deletes lets the
    # database's ON DELETE CASCADE do the cleanup.
    application = relationship(
        "Application",
        backref=backref("cover_letter", uselist=False, passive_deletes=True),
    )


# Where a draft came from.
DRAFT_SOURCES = ("generated", "uploaded")


class CoverLetterDraft(Base):
    """
    A cover letter .docx for one job, made before applying: either built from
    the user's template with the text they confirmed, or a file they uploaded
    instead. It becomes "the letter that was sent" once an application points
    to it. Drafts that were never sent are deleted after 24 hours (see
    routers/cover_letter.py).
    """

    __tablename__ = "cover_letter_drafts"

    id = Column(Integer, primary_key=True, index=True)

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)

    # SET NULL so deleting the template doesn't delete a letter already sent.
    template_id = Column(
        Integer, ForeignKey("cover_letter_templates.id", ondelete="SET NULL"), nullable=True
    )

    # NULL until the user applies with it. unique=True: one draft per application.
    application_id = Column(
        Integer, ForeignKey("applications.id", ondelete="SET NULL"), nullable=True, unique=True
    )

    source = Column(String(20), nullable=False)  # one of DRAFT_SOURCES

    # Download name, and the real location on disk (same split as resumes).
    filename = Column(String(255), nullable=False)
    filepath = Column(Text, nullable=False)

    # Plain-text version of the letter (what the recruiter's text view shows).
    text = Column(Text, nullable=False)

    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)

    # backref adds `application.cover_letter_draft` (None for applications
    # sent without a .docx, including older text-only letters).
    application = relationship(
        "Application",
        backref=backref("cover_letter_draft", uselist=False, passive_deletes=True),
    )

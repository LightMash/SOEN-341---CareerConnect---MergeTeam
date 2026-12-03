"""
Central import point so the rest of the app writes `from models import User, Resume`
regardless of which file a model actually lives in.

When you add a new model (e.g. Job, Application), create its own file in this
folder and add one import line here. This file is the only place a new
teammate's model-addition touches, and it's a one-line append — low risk of
a merge conflict even if two people add a model in the same sprint.

Importing a model here is also what registers its table with SQLAlchemy, so
`Base.metadata.create_all()` in app.py knows to create it.
"""

from .user import User
from .resume import Resume
from .profile import Profile
from .job import Job
from .application import Application, ApplicationStatusHistory
from .notification import Notification
from .resume_feedback import ResumeFeedback
from .study_chat import StudyChat, StudyChatMessage
from .password_reset import PasswordResetCode
from .cover_letter import CoverLetterTemplate, ApplicationCoverLetter, CoverLetterDraft
from .saved_job import SavedJob

__all__ = [
    "User",
    "Resume",
    "Profile",
    "Job",
    "Application",
    "ApplicationStatusHistory",
    "Notification",
    "ResumeFeedback",
    "StudyChat",
    "StudyChatMessage",
    "PasswordResetCode",
    "CoverLetterTemplate",
    "ApplicationCoverLetter",
    "CoverLetterDraft",
    "SavedJob",
]
"""
Central import point so the rest of the app writes `from schemas import UserCreate, ...`
regardless of which file a schema actually lives in.

When you add a new feature's schemas, create its own file in this folder and
add one import line here.
"""

from .auth import ( 
    UserCreate, UserLogin, UserOut, TokenResponse, GoogleLogin, GoogleAuthResponse,
    PasswordResetRequest, PasswordResetConfirm, MessageResponse
)
from .resume import ResumeOut, ResumeUploadResponse
from .profile import EducationItem, ExperienceItem, ProfileUpdate, ProfileOut
from .job import JobIn, JobOut
from .application import (
    ApplicationCreate,
    ApplicationOut,
    ApplicationSubmitResponse,
    StatusUpdate,
    ApplicantOut,
    StatusChangeOut,
    ApplicationStatsOut,
    PeriodCount,
    ApplicationCoverLetterIn,
    ApplicationCoverLetterOut,
)
from .notification import (
    NotificationOut,
    UnreadCountOut,
)
from .resume_feedback import (
    AIFeedback,
    AISuggestion,
    FeedbackRequest,
    ResumeFeedbackOut,
    SuggestionOut,
)
from .study_partner import (
    CertificationOut,
    CertificationsOut,
    StudyChatOut,
    StudyMessageIn,
    StudyMessageOut,
    StudyPartnerReply,
)
from .cover_letter import (
    CoverLetterBuildRequest,
    CoverLetterDraftOut,
    CoverLetterGenerateOut,
    CoverLetterGenerateRequest,
    CoverLetterParagraph,
    CoverLetterTemplateOut,
    CoverLetterTemplateRename,
    CoverLetterTemplateUploadResponse,
)

__all__ = [
    "UserCreate",
    "UserLogin",
    "UserOut",
    "TokenResponse",
    "GoogleLogin",
    "GoogleAuthResponse",
    "ResumeOut",
    "ResumeUploadResponse",
    "EducationItem",
    "ExperienceItem",
    "ProfileUpdate",
    "ProfileOut",
    "JobIn",
    "JobOut",
    "ApplicationCreate",
    "ApplicationOut",
    "ApplicationSubmitResponse",
    "StatusUpdate",
    "ApplicantOut",
    "StatusChangeOut",
    "ApplicationStatsOut",
    "PeriodCount",
    "NotificationOut",
    "UnreadCountOut",
    "AIFeedback",
    "AISuggestion",
    "FeedbackRequest",
    "ResumeFeedbackOut",
    "SuggestionOut",
    "StudyPartnerReply",
    "StudyMessageIn",
    "StudyMessageOut",
    "StudyChatOut",
    "CertificationOut",
    "CertificationsOut",
    "PasswordResetRequest",
    "PasswordResetConfirm",
    "MessageResponse",
    "ApplicationCoverLetterIn",
    "ApplicationCoverLetterOut",
    "CoverLetterTemplateOut",
    "CoverLetterTemplateUploadResponse",
    "CoverLetterTemplateRename",
    "CoverLetterGenerateRequest",
    "CoverLetterGenerateOut",
    "CoverLetterParagraph",
    "CoverLetterBuildRequest",
    "CoverLetterDraftOut",
]

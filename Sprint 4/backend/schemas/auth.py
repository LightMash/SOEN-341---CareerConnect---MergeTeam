"""
Owner: Auth feature (registration/login).
Pydantic request/response shapes for /api/register, /api/login, /api/profile, /api/auth/google,
/api/auth/password-reset/request, /api/auth/password-reset/confirm
"""

from pydantic import BaseModel, EmailStr, Field
from typing import Literal


class UserCreate(BaseModel):
    full_name: str = Field(min_length=1)
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)  # bcrypt cannot hash beyond 72 bytes
    role: Literal["job_seeker", "recruiter"] = "job_seeker"


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: int
    full_name: str
    email: str
    role: str

    class Config:
        from_attributes = True  # lets us build this straight from the SQLAlchemy model


class TokenResponse(BaseModel):
    message: str
    token: str
    user: UserOut


class GoogleLogin(BaseModel):
    # The ID token Google's button gives the browser (a signed JWT).
    credential: str = Field(min_length=1)
    # Only needed the first time someone signs in with Google, because Google
    # can't tell us whether they are a job seeker or a recruiter.
    role: Literal["job_seeker", "recruiter"] | None = None


class GoogleAuthResponse(BaseModel):
    """Either a normal login (token + user), or needs_role=True when the
    account doesn't exist yet and the frontend must ask for a role first."""

    message: str
    needs_role: bool = False
    token: str | None = None
    user: UserOut | None = None


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirm(BaseModel):
    email: EmailStr
    code: str = Field(pattern=r"^\d{6}$") # Regex: exactly 6 digits
    new_password: str = Field(min_length=8, max_length=72)


class MessageResponse(BaseModel):
    message: str

"""
Owner: Auth feature (registration/login).
"""

import secrets
import datetime
import logging

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from database import get_db
from models import User, PasswordResetCode
from schemas import ( 
    UserCreate, UserLogin, TokenResponse, UserOut, GoogleLogin, GoogleAuthResponse,
    PasswordResetRequest, PasswordResetConfirm, MessageResponse
)
from security import hash_password, verify_password, create_access_token, decode_access_token
from services import google_auth, email_service

router = APIRouter()
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/login")
logger = logging.getLogger(__name__)

MAX_RESET_ATTEMPTS = 5
RESET_REQUEST_MESSAGE = "If an account with that email exists, a reset code will be sent. Check your spam folder."
INVALID_CODE_DETAIL = "Invalid or expired reset code"


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    """Shared dependency other features (resume, jobs, applications) import
    to protect their own routes — see routers/resume.py for an example."""
    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Token is invalid or expired")
    user = db.query(User).filter(User.id == payload["user_id"]).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(payload: UserCreate, db: Session = Depends(get_db)):
    email = payload.email.lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=409, detail="An account with this email already exists")

    user = User(
        full_name=payload.full_name,
        email=email,
        password_hash=hash_password(payload.password),
        role=payload.role,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(user.id)
    return {"message": "Account created", "token": token, "user": user}


@router.post("/login", response_model=TokenResponse)
def login(payload: UserLogin, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email.lower()).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    token = create_access_token(user.id)
    return {"message": "Login successful", "token": token, "user": user}


@router.post("/auth/google", response_model=GoogleAuthResponse)
def google_sign_in(payload: GoogleLogin, db: Session = Depends(get_db)):
    """Sign in (or sign up) with a Google account.

    Existing account with the same email -> logged in, even if it was created
    with a password (Google has verified the user owns that address).
    New email + no role -> needs_role=True, nothing is created yet.
    New email + role -> account is created and logged in.
    """
    try:
        identity = google_auth.verify_google_credential(payload.credential)
    except google_auth.GoogleAuthNotConfigured:
        raise HTTPException(status_code=503, detail="Google sign-in is not configured on the server") from None
    except google_auth.InvalidGoogleToken:
        raise HTTPException(status_code=401, detail="Google sign-in failed. Please try again.") from None

    email = identity.email.lower()
    user = db.query(User).filter(User.email == email).first()
    if user:
        return {"message": "Login successful", "token": create_access_token(user.id), "user": user}

    if payload.role is None:
        return {"message": "Choose an account type to finish signing up", "needs_role": True}

    user = User(
        full_name=identity.full_name,
        email=email,
        # Google accounts have no password here. Store the hash of a random
        # secret nobody knows, so password login is impossible until the user
        # sets a real password through the password reset flow.
        password_hash=hash_password(secrets.token_urlsafe(32)),
        role=payload.role,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"message": "Account created", "token": create_access_token(user.id), "user": user}


@router.get("/profile", response_model=UserOut)
def profile(current_user: User = Depends(get_current_user)):
    return current_user


@router.post("/auth/password-reset/request", response_model=MessageResponse)
def request_password_reset(payload: PasswordResetRequest, db: Session = Depends(get_db)):
    """Send a 6-digit reset code by email.

    Returns the same message whether or not the email has an account, so this
    endpoint can't be used to check which emails are registered.
    """
    email = payload.email.lower()
    user = db.query(User).filter(User.email == email).first()
    if not user:
        return {"message": RESET_REQUEST_MESSAGE}

    # Only the newest code should work, so retire any older unused ones
    db.query(PasswordResetCode).filter(
        PasswordResetCode.user_id == user.id,
        PasswordResetCode.used.is_(False),
    ).update({"used": True})

    code = email_service.generate_reset_code()
    now = datetime.datetime.utcnow()
    reset = PasswordResetCode(
        user_id=user.id,
        code_hash=hash_password(code),
        created_at=now,
        # Same constant the email text uses, so the stated and real expiry can't drift apart
        expires_at=now + datetime.timedelta(minutes=email_service.RESET_CODE_TTL_MINUTES),
    )
    db.add(reset)
    # Commit before sending: if the commit failed after a send, the user would get a code that doesn't work
    db.commit()

    try:
        # Without SMTP_* in .env this prints the code to the uvicorn console instead
        email_service.send_reset_code(email, code)
    except email_service.EmailDeliveryError as err:
        # The user never received this code, so don't leave it valid in the DB
        reset.used = True
        db.commit()
        logger.warning("Password reset email to %s failed: %s", email, err)
        raise HTTPException(
            status_code=503, detail="Could not send the reset email. Please try again later."
        ) from None

    return {"message": RESET_REQUEST_MESSAGE}


@router.post("/auth/password-reset/confirm", response_model=MessageResponse)
def confirm_password_reset(payload: PasswordResetConfirm, db: Session = Depends(get_db)):
    """Check the code and set the new password.

    Every failure (unknown email, wrong/expired/used code, too many attempts)
    gives the same error, so the response doesn't reveal which one it was.
    """
    invalid = HTTPException(status_code=400, detail=INVALID_CODE_DETAIL)

    user = db.query(User).filter(User.email == payload.email.lower()).first()
    if not user:
        raise invalid

    # Newest unused code for this user (older ones were retired by /request)
    reset = (
        db.query(PasswordResetCode)
        .filter(PasswordResetCode.user_id == user.id, PasswordResetCode.used.is_(False))
        .order_by(PasswordResetCode.created_at.desc())
        .first()
    )
    if (
        not reset
        or reset.expires_at < datetime.datetime.utcnow()
        or reset.attempts >= MAX_RESET_ATTEMPTS
    ):
        raise invalid

    if not verify_password(payload.code, reset.code_hash):
        reset.attempts += 1
        db.commit()  # Commit before raising so the failed attempt is actually counted
        raise invalid

    user.password_hash = hash_password(payload.new_password)
    reset.used = True
    db.commit()
    return {"message": "Password has been reset. You can now log in."}
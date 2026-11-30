"""
Owner: Auth feature (registration/login).
"""

import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from database import get_db
from models import User
from schemas import UserCreate, UserLogin, TokenResponse, UserOut, GoogleLogin, GoogleAuthResponse
from security import hash_password, verify_password, create_access_token, decode_access_token
from services import google_auth

router = APIRouter()
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/login")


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

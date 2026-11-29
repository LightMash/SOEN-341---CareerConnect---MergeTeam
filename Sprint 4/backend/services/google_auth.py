"""
Verifies the ID token that the "Sign in with Google" button hands to the
frontend, and turns it into the few facts the auth router needs.

How the flow works:
  1. The browser shows Google's button. When the user picks an account,
     Google gives the browser a signed ID token (a JWT) about that user.
  2. The frontend posts that token to POST /api/auth/google.
  3. This module checks the token's signature against Google's public keys,
     and checks that it was issued for OUR app (the audience) and has not
     expired. Only then do we trust the email inside it.

No client secret is needed for this flow: an ID token is proof of who the
user is, and verifying it only needs Google's public keys and our client ID.
"""

import os
from dataclasses import dataclass

from google.auth.transport import requests as google_requests
from google.oauth2 import id_token


class GoogleAuthNotConfigured(Exception):
    """GOOGLE_CLIENT_ID is missing from the backend environment."""


class InvalidGoogleToken(Exception):
    """The token is forged, expired, meant for another app, or unverified."""


@dataclass
class GoogleIdentity:
    email: str
    full_name: str


def client_id() -> str:
    value = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    if not value:
        raise GoogleAuthNotConfigured()
    return value


def verify_google_credential(credential: str) -> GoogleIdentity:
    """Return the verified identity inside a Google ID token, or raise."""
    audience = client_id()
    try:
        # Downloads (and caches) Google's public keys, verifies the signature,
        # the expiry, the issuer (accounts.google.com) and the audience.
        claims = id_token.verify_oauth2_token(credential, google_requests.Request(), audience)
    except ValueError as err:
        raise InvalidGoogleToken(str(err)) from err

    email = (claims.get("email") or "").strip().lower()
    # Only trust addresses Google has verified; otherwise someone could create
    # a Google account with another person's address and take over their account here.
    if not email or not claims.get("email_verified"):
        raise InvalidGoogleToken("Google account email is not verified")

    full_name = (claims.get("name") or "").strip() or email.split("@")[0]
    return GoogleIdentity(email=email, full_name=full_name[:120])

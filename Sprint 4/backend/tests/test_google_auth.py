"""
Automated tests for "Sign in with Google".
Covers: POST /api/auth/google, and the token checks in services/google_auth.py

Google is never contacted: the tests replace the token verification with a
fake, so they run offline and in CI without any Google credentials.
"""

import uuid

import pytest

from conftest import DEFAULT_PASSWORD
from services import google_auth


def _google_email() -> str:
    return f"google-{uuid.uuid4().hex[:12]}@gmail.com"


@pytest.fixture
def fake_google(monkeypatch):
    """Make every credential "valid" for the identity the test chooses.

        fake_google(email="a@gmail.com", name="Ana")   # next calls return Ana
    """
    state = {"identity": None}

    def _verify(credential: str) -> google_auth.GoogleIdentity:
        if credential == "bad-token":
            raise google_auth.InvalidGoogleToken("bad signature")
        return state["identity"]

    monkeypatch.setattr(google_auth, "verify_google_credential", _verify)

    def _set(email: str, name: str = "Google User") -> None:
        state["identity"] = google_auth.GoogleIdentity(email=email, full_name=name)

    return _set


def _google(client, credential="good-token", role=None):
    body = {"credential": credential}
    if role:
        body["role"] = role
    return client.post("/api/auth/google", json=body)


# ----------------------------------------------------------------------------
# The endpoint
# ----------------------------------------------------------------------------
def test_new_google_user_without_role_is_asked_for_one(client, fake_google):
    email = _google_email()
    fake_google(email)

    response = _google(client)

    assert response.status_code == 200
    body = response.json()
    assert body["needs_role"] is True
    assert body["token"] is None                     # nothing is created yet
    # Asking again still needs a role, proving no account was saved
    assert _google(client).json()["needs_role"] is True


def test_new_google_user_with_role_gets_account_and_token(client, fake_google):
    email = _google_email()
    fake_google(email, name="Ana Google")

    response = _google(client, role="recruiter")

    assert response.status_code == 200
    body = response.json()
    assert body["needs_role"] is False
    assert body["token"]
    assert body["user"]["email"] == email
    assert body["user"]["full_name"] == "Ana Google"
    assert body["user"]["role"] == "recruiter"


def test_token_from_google_sign_in_works_on_protected_routes(client, fake_google):
    fake_google(_google_email())
    token = _google(client, role="job_seeker").json()["token"]

    response = client.get("/api/profile", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200


def test_returning_google_user_logs_in_to_same_account(client, fake_google):
    fake_google(_google_email())
    first = _google(client, role="job_seeker").json()

    second = _google(client).json()                  # no role needed the second time

    assert second["needs_role"] is False
    assert second["user"]["id"] == first["user"]["id"]


def test_role_is_ignored_for_existing_account(client, fake_google):
    fake_google(_google_email())
    created = _google(client, role="job_seeker").json()

    again = _google(client, role="recruiter").json()

    assert again["user"]["id"] == created["user"]["id"]
    assert again["user"]["role"] == "job_seeker"     # Google sign-in can't change a role


def test_google_sign_in_links_to_existing_password_account(client, fake_google, make_user):
    existing = make_user(role="recruiter")
    fake_google(existing.email)

    body = _google(client).json()

    assert body["user"]["id"] == existing.id
    assert body["user"]["role"] == "recruiter"


def test_password_login_still_works_after_google_sign_in(client, fake_google, make_user):
    existing = make_user()
    fake_google(existing.email)
    _google(client)

    response = client.post("/api/login", json={"email": existing.email, "password": DEFAULT_PASSWORD})

    assert response.status_code == 200


def test_google_only_account_cannot_log_in_with_a_password(client, fake_google):
    email = _google_email()
    fake_google(email)
    _google(client, role="job_seeker")

    response = client.post("/api/login", json={"email": email, "password": DEFAULT_PASSWORD})

    assert response.status_code == 401


def test_email_from_google_is_matched_case_insensitively(client, fake_google, make_user):
    existing = make_user()
    fake_google(existing.email.upper())

    body = _google(client).json()

    assert body["user"]["id"] == existing.id


def test_invalid_google_token_is_rejected(client, fake_google):
    response = _google(client, credential="bad-token")

    assert response.status_code == 401
    assert "token" not in response.json()


def test_missing_credential_is_rejected(client):
    response = client.post("/api/auth/google", json={})

    assert response.status_code == 422


def test_unknown_role_is_rejected(client, fake_google):
    fake_google(_google_email())

    response = client.post("/api/auth/google", json={"credential": "good-token", "role": "admin"})

    assert response.status_code == 422


def test_server_without_client_id_returns_503(client, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)

    response = _google(client)

    assert response.status_code == 503


# ----------------------------------------------------------------------------
# The token checks (services/google_auth.py)
# ----------------------------------------------------------------------------
@pytest.fixture
def google_claims(monkeypatch):
    """Replace Google's signature check and return the claims the test sets."""
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id.apps.googleusercontent.com")
    claims = {}
    seen = {}

    def _verify(token, request, audience):
        seen["audience"] = audience
        if token == "expired":
            raise ValueError("Token expired")
        return claims

    monkeypatch.setattr(google_auth.id_token, "verify_oauth2_token", _verify)
    return claims, seen


def test_verify_returns_lowercased_email_and_name(google_claims):
    claims, seen = google_claims
    claims.update(email="Ana@Gmail.com", email_verified=True, name="Ana")

    identity = google_auth.verify_google_credential("token")

    assert identity.email == "ana@gmail.com"
    assert identity.full_name == "Ana"
    assert seen["audience"] == "test-client-id.apps.googleusercontent.com"   # checked against OUR app


def test_verify_falls_back_to_email_name_when_google_has_no_name(google_claims):
    claims, _ = google_claims
    claims.update(email="no.name@gmail.com", email_verified=True)

    assert google_auth.verify_google_credential("token").full_name == "no.name"


def test_verify_rejects_unverified_email(google_claims):
    claims, _ = google_claims
    claims.update(email="ana@gmail.com", email_verified=False)

    with pytest.raises(google_auth.InvalidGoogleToken):
        google_auth.verify_google_credential("token")


def test_verify_rejects_token_google_refuses(google_claims):
    with pytest.raises(google_auth.InvalidGoogleToken):
        google_auth.verify_google_credential("expired")


def test_verify_requires_client_id(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "  ")

    with pytest.raises(google_auth.GoogleAuthNotConfigured):
        google_auth.verify_google_credential("token")

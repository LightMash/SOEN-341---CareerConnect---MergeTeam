"""
Automated tests for the password reset flow (US-14).
Covers: POST /api/auth/password-reset/request, POST /api/auth/password-reset/confirm

No email is ever sent: send_reset_code is swapped for a fake that records the
code instead, so the tests can read the code a user "received" and type it in.
That keeps the tests offline and runnable in CI without SMTP credentials.
"""

import uuid

import pytest

from conftest import DEFAULT_PASSWORD
from routers.auth import MAX_RESET_ATTEMPTS
from services import email_service

NEW_PASSWORD = "NewPassword456"


@pytest.fixture(autouse=True)
def sent_emails(monkeypatch):
    """
    Runs automatically before EVERY test in this file, so a real email can never
    go out even if the developer's backend/.env has SMTP values.
    Returns the list of (to_email, code) the fake "sent", newest last.
    """
    sent = []

    def _send(to_email: str, code: str) -> bool:
        sent.append((to_email, code))
        return True                                   # True = "emailed", like the real one

    # The router calls email_service.send_reset_code(...), so patching the module attribute is enough
    monkeypatch.setattr(email_service, "send_reset_code", _send)
    return sent


def _new_email() -> str:
    return f"reset-{uuid.uuid4().hex[:12]}@example.com"


def _request(client, email: str):
    return client.post("/api/auth/password-reset/request", json={"email": email})


def _confirm(client, email: str, code: str, new_password: str = NEW_PASSWORD):
    return client.post(
        "/api/auth/password-reset/confirm",
        json={"email": email, "code": code, "new_password": new_password},
    )


def _login(client, email: str, password: str):
    return client.post("/api/login", json={"email": email, "password": password})


def _get_code(client, sent_emails, email: str) -> str:
    """Request a reset and return the code the user would find in their inbox."""
    assert _request(client, email).status_code == 200
    return sent_emails[-1][1]


def _wrong(code: str) -> str:
    """A valid-looking 6-digit code that is guaranteed to differ from `code`."""
    return f"{(int(code) + 1) % 1_000_000:06d}"


# ----------------------------------------------------------------------------
# Requesting a code
# ----------------------------------------------------------------------------
def test_request_sends_a_six_digit_code_to_the_user(client, user, sent_emails):
    response = _request(client, user.email)

    assert response.status_code == 200
    assert len(sent_emails) == 1
    to_email, code = sent_emails[0]
    assert to_email == user.email
    assert len(code) == 6 and code.isdigit()


def test_request_for_unknown_email_looks_the_same_but_sends_nothing(client, user, sent_emails):
    # Security: the response must not reveal whether an email is registered.
    unknown = _request(client, _new_email())
    known = _request(client, user.email)

    assert unknown.status_code == known.status_code == 200
    assert unknown.json()["message"] == known.json()["message"]
    assert [to for to, _ in sent_emails] == [user.email]  # only the real account got an email


def test_request_email_is_case_insensitive(client, user, sent_emails):
    response = _request(client, user.email.upper())

    assert response.status_code == 200
    assert sent_emails[0][0] == user.email            # sent to the stored (lowercase) address


def test_request_rejects_invalid_email(client):
    response = _request(client, "not-an-email")

    assert response.status_code == 422


def test_delivery_failure_returns_503_and_code_is_not_usable(client, user, monkeypatch):
    captured = {}

    def _failing_send(to_email: str, code: str) -> bool:
        captured["code"] = code
        raise email_service.EmailDeliveryError("SMTP server unreachable")

    monkeypatch.setattr(email_service, "send_reset_code", _failing_send)

    response = _request(client, user.email)

    assert response.status_code == 503
    # The user never got the email, so the code that was generated must not work
    assert _confirm(client, user.email, captured["code"]).status_code == 400


# ----------------------------------------------------------------------------
# Confirming with the code
# ----------------------------------------------------------------------------
def test_correct_code_changes_the_password(client, user, sent_emails):
    code = _get_code(client, sent_emails, user.email)

    response = _confirm(client, user.email, code)

    assert response.status_code == 200
    assert _login(client, user.email, NEW_PASSWORD).status_code == 200
    assert _login(client, user.email, DEFAULT_PASSWORD).status_code == 401   # old password no longer works


def test_confirm_email_is_case_insensitive(client, user, sent_emails):
    code = _get_code(client, sent_emails, user.email)

    response = _confirm(client, user.email.upper(), code)

    assert response.status_code == 200


def test_code_cannot_be_used_twice(client, user, sent_emails):
    code = _get_code(client, sent_emails, user.email)
    assert _confirm(client, user.email, code).status_code == 200

    second = _confirm(client, user.email, code, new_password="AnotherPassword789")

    assert second.status_code == 400
    assert _login(client, user.email, NEW_PASSWORD).status_code == 200      # first reset still stands


def test_wrong_code_is_rejected_and_password_is_unchanged(client, user, sent_emails):
    code = _get_code(client, sent_emails, user.email)

    response = _confirm(client, user.email, _wrong(code))

    assert response.status_code == 400
    assert _login(client, user.email, DEFAULT_PASSWORD).status_code == 200


def test_code_is_locked_after_too_many_wrong_attempts(client, user, sent_emails):
    code = _get_code(client, sent_emails, user.email)
    for _ in range(MAX_RESET_ATTEMPTS):
        assert _confirm(client, user.email, _wrong(code)).status_code == 400

    # Even the correct code is refused now, so guessing can't go on forever
    response = _confirm(client, user.email, code)

    assert response.status_code == 400
    assert _login(client, user.email, DEFAULT_PASSWORD).status_code == 200


def test_new_request_works_after_lockout(client, user, sent_emails):
    old_code = _get_code(client, sent_emails, user.email)
    for _ in range(MAX_RESET_ATTEMPTS):
        _confirm(client, user.email, _wrong(old_code))

    new_code = _get_code(client, sent_emails, user.email)

    assert _confirm(client, user.email, new_code).status_code == 200


def test_expired_code_is_rejected(client, user, sent_emails, monkeypatch):
    # The router computes expires_at from this constant, so a negative TTL
    # creates a code that is already expired - no need to wait 15 minutes.
    monkeypatch.setattr(email_service, "RESET_CODE_TTL_MINUTES", -1)
    code = _get_code(client, sent_emails, user.email)

    response = _confirm(client, user.email, code)

    assert response.status_code == 400


def test_new_request_retires_the_previous_code(client, user, sent_emails, monkeypatch):
    # Fixed codes so the two requests are guaranteed to produce different ones
    codes = iter(["111111", "222222"])
    monkeypatch.setattr(email_service, "generate_reset_code", lambda: next(codes))
    _request(client, user.email)
    _request(client, user.email)

    assert _confirm(client, user.email, "111111").status_code == 400        # older code no longer works
    assert _confirm(client, user.email, "222222").status_code == 200


def test_code_only_works_for_the_account_it_was_sent_to(client, make_user, sent_emails):
    owner = make_user()
    other = make_user()
    code = _get_code(client, sent_emails, owner.email)

    response = _confirm(client, other.email, code)

    assert response.status_code == 400
    assert _login(client, other.email, DEFAULT_PASSWORD).status_code == 200


def test_unknown_email_gives_same_error_as_wrong_code(client, user, sent_emails):
    # Security: confirm must not reveal whether an email is registered either.
    code = _get_code(client, sent_emails, user.email)

    unknown = _confirm(client, _new_email(), code)
    wrong = _confirm(client, user.email, _wrong(code))

    assert unknown.status_code == wrong.status_code == 400
    assert unknown.json()["detail"] == wrong.json()["detail"]


# Each tuple is (field to change, bad value). Same parametrize pattern as test_auth.py.
@pytest.mark.parametrize(
    "field, bad_value",
    [
        ("code", "12345"),                # fewer than 6 digits
        ("code", "1234567"),              # more than 6 digits
        ("code", "12a456"),               # not all digits
        ("new_password", "short"),        # fewer than 8 characters
        ("new_password", "x" * 73),       # more than 72 (bcrypt's limit)
        ("email", "not-an-email"),
    ],
)
def test_confirm_rejects_invalid_input(client, user, field, bad_value):
    payload = {"email": user.email, "code": "123456", "new_password": NEW_PASSWORD, field: bad_value}

    response = client.post("/api/auth/password-reset/confirm", json=payload)

    assert response.status_code == 422
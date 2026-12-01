"""
Unit tests for services/email_service.py
Covers: generate_reset_code, the code split, the console fallback, sending
through SMTP (STARTTLS and SSL), the email's content, and delivery errors.

No email is ever sent: smtplib.SMTP and smtplib.SMTP_SSL are swapped for a
small fake that records what the service did. That keeps the tests offline,
fast, and runnable in CI without SMTP credentials.
"""

import smtplib

import pytest

from services import email_service
from services.email_service import (
    RESET_CODE_TTL_MINUTES,
    EmailDeliveryError,
    generate_reset_code,
    send_reset_code,
)

SMTP_VARS = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM")
RECIPIENT = "ana@example.com"


# -----------------------------------------------------------------------------
# A fake SMTP server
# -----------------------------------------------------------------------------
class FakeServer:
    """
    Mimics an smtplib.SMTP / SMTP_SSL connection: records each call in order.
    `fail_on` maps a method name to the exception that method should raise.
    """

    def __init__(self, kind, host, port, timeout, fail_on):
        self.kind = kind            # "smtp" (port 587) or "ssl" (port 465)
        self.host = host
        self.port = port
        self.timeout = timeout
        self.fail_on = fail_on
        self.calls = []
        self.login_args = None
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.calls.append("close")
        return False                # never swallow the exception

    def _record(self, name):
        self.calls.append(name)
        if name in self.fail_on:
            raise self.fail_on[name]

    def starttls(self, context=None):
        self._record("starttls")

    def login(self, user, password):
        self._record("login")
        self.login_args = (user, password)

    def send_message(self, message):
        self._record("send_message")
        self.sent.append(message)


@pytest.fixture(autouse=True)
def no_smtp_env(monkeypatch):
    """
    Every test starts with SMTP NOT configured, even if the developer's
    backend/.env has real SMTP values (app.py loads .env into the environment).
    """
    for name in SMTP_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def smtp_env(monkeypatch):
    """Configure SMTP like a real .env would (port 587 / STARTTLS)."""
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USER", "login@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "smtp-secret")
    monkeypatch.setenv("SMTP_FROM", "noreply@careerconnect.test")


@pytest.fixture
def fake_smtp(monkeypatch):
    """
    Returns a function that installs the fake server:
        servers = fake_smtp()                                  # everything works
        servers = fake_smtp(fail_on={"login": SomeError()})    # login fails
        servers = fake_smtp(connect_error=TimeoutError())      # can't connect
    `servers` then lists every connection the service opened.
    """

    def _install(fail_on=None, connect_error=None) -> list[FakeServer]:
        servers = []

        def _connector(kind):
            def _connect(host, port, timeout=None, context=None):
                if connect_error:
                    raise connect_error
                server = FakeServer(kind, host, port, timeout, fail_on or {})
                servers.append(server)
                return server

            return _connect

        monkeypatch.setattr(email_service.smtplib, "SMTP", _connector("smtp"))
        monkeypatch.setattr(email_service.smtplib, "SMTP_SSL", _connector("ssl"))
        return servers

    return _install


def _sent_message(servers):
    """The one email the service sent, after checking it sent exactly one."""
    assert len(servers) == 1
    assert len(servers[0].sent) == 1
    return servers[0].sent[0]


# -----------------------------------------------------------------------------
# Generating and formatting the code
# -----------------------------------------------------------------------------
@pytest.mark.parametrize("length", [6, 8])
def test_generated_code_has_requested_number_of_digits(length):
    code = generate_reset_code(length)

    assert len(code) == length
    assert code.isdigit()


def test_generated_code_defaults_to_six_digits():
    assert len(generate_reset_code()) == 6


@pytest.mark.parametrize("length", [0, 4, 7, 10])
def test_generated_code_rejects_other_lengths(length):
    with pytest.raises(ValueError):
        generate_reset_code(length)


def test_generated_codes_are_not_all_the_same():
    codes = {generate_reset_code() for _ in range(50)}

    assert len(codes) > 1               # 50 identical codes would mean it isn't random


@pytest.mark.parametrize(
    ("code", "expected"),
    [("123456", ("123", "456")), ("12345678", ("1234", "5678"))],
)
def test_code_is_split_in_the_middle(code, expected):
    assert email_service._split_code(code) == expected


# -----------------------------------------------------------------------------
# Console fallback (SMTP not configured)
# -----------------------------------------------------------------------------
def test_without_smtp_config_code_is_printed_instead(fake_smtp, capsys):
    servers = fake_smtp()

    sent = send_reset_code(RECIPIENT, "123456")

    assert sent is False
    output = capsys.readouterr().out
    assert RECIPIENT in output
    assert "123 456" in output
    assert f"{RESET_CODE_TTL_MINUTES} min" in output
    assert servers == []                # no connection was even attempted


@pytest.mark.parametrize("missing", ["SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD"])
def test_any_missing_required_variable_falls_back_to_console(smtp_env, fake_smtp, monkeypatch, capsys, missing):
    monkeypatch.delenv(missing)
    servers = fake_smtp()

    assert send_reset_code(RECIPIENT, "123456") is False
    assert "123 456" in capsys.readouterr().out
    assert servers == []


def test_blank_variable_counts_as_missing(smtp_env, fake_smtp, monkeypatch):
    monkeypatch.setenv("SMTP_PASSWORD", "   ")
    servers = fake_smtp()

    assert send_reset_code(RECIPIENT, "123456") is False
    assert servers == []


# -----------------------------------------------------------------------------
# Sending through SMTP
# -----------------------------------------------------------------------------
def test_port_587_upgrades_with_starttls_before_logging_in(smtp_env, fake_smtp, capsys):
    servers = fake_smtp()

    sent = send_reset_code(RECIPIENT, "123456")

    assert sent is True
    server = servers[0]
    assert server.kind == "smtp"
    assert (server.host, server.port) == ("smtp.example.com", 587)
    # TLS must be on BEFORE the password is sent
    assert server.calls == ["starttls", "login", "send_message", "close"]
    assert server.login_args == ("login@example.com", "smtp-secret")
    assert server.timeout == email_service.SMTP_TIMEOUT_SECONDS
    assert "123 456" not in capsys.readouterr().out     # nothing leaked to the console


def test_port_465_uses_ssl_without_starttls(smtp_env, fake_smtp, monkeypatch):
    monkeypatch.setenv("SMTP_PORT", "465")
    servers = fake_smtp()

    assert send_reset_code(RECIPIENT, "123456") is True
    assert servers[0].kind == "ssl"
    assert servers[0].port == 465
    assert servers[0].calls == ["login", "send_message", "close"]


def test_port_defaults_to_587(smtp_env, fake_smtp, monkeypatch):
    monkeypatch.delenv("SMTP_PORT")
    servers = fake_smtp()

    send_reset_code(RECIPIENT, "123456")

    assert servers[0].port == 587
    assert servers[0].kind == "smtp"


def test_email_headers(smtp_env, fake_smtp):
    servers = fake_smtp()

    send_reset_code(RECIPIENT, "123456")

    message = _sent_message(servers)
    assert message["To"] == RECIPIENT
    assert message["From"] == "CareerConnect <noreply@careerconnect.test>"
    assert "123 456" in message["Subject"]


def test_sender_defaults_to_smtp_user(smtp_env, fake_smtp, monkeypatch):
    monkeypatch.delenv("SMTP_FROM")
    servers = fake_smtp()

    send_reset_code(RECIPIENT, "123456")

    assert _sent_message(servers)["From"] == "CareerConnect <login@example.com>"


def test_email_has_plain_text_and_html_versions(smtp_env, fake_smtp):
    servers = fake_smtp()

    send_reset_code(RECIPIENT, "123456")

    message = _sent_message(servers)
    text = message.get_body(preferencelist=("plain",)).get_content()
    html = message.get_body(preferencelist=("html",)).get_content()
    assert "123 456" in text
    assert "123&nbsp;456" in html
    assert f"{RESET_CODE_TTL_MINUTES} minutes" in text
    assert f"{RESET_CODE_TTL_MINUTES} minutes" in html
    assert "{" not in html              # no f-string placeholder left unfilled


def test_eight_digit_code_is_split_four_and_four(smtp_env, fake_smtp):
    servers = fake_smtp()

    send_reset_code(RECIPIENT, "12345678")

    message = _sent_message(servers)
    assert "1234 5678" in message["Subject"]
    assert "1234&nbsp;5678" in message.get_body(preferencelist=("html",)).get_content()


def test_code_given_as_int_or_with_spaces_is_accepted(smtp_env, fake_smtp):
    servers = fake_smtp()

    send_reset_code(RECIPIENT, 123456)
    send_reset_code(RECIPIENT, " 654321 ")

    assert "123 456" in servers[0].sent[0]["Subject"]
    assert "654 321" in servers[1].sent[0]["Subject"]


# -----------------------------------------------------------------------------
# Errors
# -----------------------------------------------------------------------------
@pytest.mark.parametrize("bad_code", ["12a456", "123 456", "", "abcdef"])
def test_non_digit_code_is_rejected_before_anything_is_sent(smtp_env, fake_smtp, bad_code):
    servers = fake_smtp()

    with pytest.raises(ValueError):
        send_reset_code(RECIPIENT, bad_code)

    assert servers == []


def test_non_digit_code_is_rejected_in_console_mode_too(fake_smtp, capsys):
    fake_smtp()

    with pytest.raises(ValueError):
        send_reset_code(RECIPIENT, "not-a-code")

    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    ("step", "error"),
    [
        ("starttls", smtplib.SMTPNotSupportedError("STARTTLS extension not supported")),
        ("login", smtplib.SMTPAuthenticationError(535, b"Authentication failed")),
        ("send_message", smtplib.SMTPRecipientsRefused({RECIPIENT: (550, b"No such user")})),
    ],
)
def test_smtp_failure_raises_email_delivery_error(smtp_env, fake_smtp, step, error):
    servers = fake_smtp(fail_on={step: error})

    with pytest.raises(EmailDeliveryError) as caught:
        send_reset_code(RECIPIENT, "123456")

    assert caught.value.__cause__ is error           # original error kept for debugging
    assert servers[0].calls[-1] == "close"           # connection still closed


@pytest.mark.parametrize(
    "error",
    [TimeoutError("timed out"), ConnectionRefusedError("refused"), OSError("Name or service not known")],
)
def test_unreachable_server_raises_email_delivery_error(smtp_env, fake_smtp, error):
    fake_smtp(connect_error=error)

    with pytest.raises(EmailDeliveryError):
        send_reset_code(RECIPIENT, "123456")
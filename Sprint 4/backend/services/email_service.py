"""
Sends password-reset codes by email.

How it works:
  - If the SMTP_* variables are set in backend/.env, the code is emailed
    through that server (HTML version + plain-text fallback for clients
    that don't render HTML).
  - If any required one is missing, the code is printed to the backend
    console instead, so the reset flow still works on a teammate's machine
    with no email account set up.

This module only SENDS the code. The auth router is responsible for
generating it (generate_reset_code), storing a HASH of it with an expiry
of RESET_CODE_TTL_MINUTES, and checking both when the user submits it.

.env variables:
  SMTP_HOST       e.g. smtp-relay.brevo.com or smtp.gmail.com
  SMTP_PORT       587 (STARTTLS) or 465 (implicit SSL). Defaults to 587.
  SMTP_USER       SMTP login
  SMTP_PASSWORD   SMTP password / SMTP key / app password
  SMTP_FROM       Address shown as the sender. Defaults to SMTP_USER.
                  (Needed for Brevo, where the login is not your sender address.)
"""

import os
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

# Shown in the email; the router should use the same value for expires_at
# so the text and the actual expiry can't drift apart.
RESET_CODE_TTL_MINUTES = 15

SENDER_NAME = "CareerConnect"
SMTP_TIMEOUT_SECONDS = 10

# Values reused from the frontend's light theme (index.css .cc-dashboard and
# styles/auth.css). Email clients strip <style> blocks and CSS variables, so
# everything is inlined as literal values on each element instead.
FONT = "'Avenir Next', Avenir, 'Segoe UI', system-ui, sans-serif"  # --cc-font
MONO = "ui-monospace, 'SF Mono', Menlo, Consolas, monospace"        # --mono, plus Mac fallbacks
ACCENT = "#2742d6"        # --cc-accent / --cc-side
BRAND_SECOND = "#ffd166"  # --cc-brand-second ("Connect" in the sidebar)
INK = "#141a2e"           # --cc-ink
MUTED = "#6b7289"         # --cc-muted
LINE = "#e3e6ee"          # --cc-line
SOFT = "#f6f8ff"          # --cc-soft (page background)
DASH = "#c9d0f5"          # --cc-dash
PAPER = "#ffffff"         # --cc-paper (card)


class EmailDeliveryError(Exception):
    """SMTP is configured, but the server refused the message or couldn't be reached."""


def generate_reset_code(length: int = 6) -> str:
    """Return a random numeric code of 6 or 8 digits."""
    if length not in (6, 8):
        raise ValueError("Reset codes must be 6 or 8 digits")
    # secrets, not random: random is predictable, which would make codes guessable
    return "".join(str(secrets.randbelow(10)) for _ in range(length))


def _split_code(code: str) -> tuple[str, str]:
    """'123456' -> ('123', '456'), '12345678' -> ('1234', '5678')."""
    middle = len(code) // 2
    return code[:middle], code[middle:]


def _smtp_config() -> dict | None:
    """Read SMTP settings from the environment, or None if any required one is missing."""
    host = os.environ.get("SMTP_HOST", "").strip()
    user = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "").strip()
    if not (host and user and password):
        return None
    return {
        "host": host,
        "port": int(os.environ.get("SMTP_PORT", "587").strip() or 587),
        "user": user,
        "password": password,
        "sender": os.environ.get("SMTP_FROM", "").strip() or user,
    }


def _build_text(first: str, second: str) -> str:
    """Plain-text version, shown by clients that block or don't render HTML."""
    return (
        "CareerConnect - password reset\n\n"
        "Use this code to reset your password:\n\n"
        f"    {first} {second}\n\n"
        f"It expires in {RESET_CODE_TTL_MINUTES} minutes.\n\n"
        "If you didn't ask to reset your password, you can ignore this email. "
        "Your password won't change.\n"
    )

def _build_html(first: str, second: str) -> str:
    """
    HTML version. Layout is done with tables because Outlook and several
    webmail clients ignore flexbox/grid; styles are inline for the same reason.
    Mirrors the login card: blue brand bar, white rounded card, icon square,
    bold title + muted subtitle.
    """
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <!-- Ask clients not to auto-invert the colours (light theme only) -->
  <meta name="color-scheme" content="light">
  <meta name="supported-color-schemes" content="light">
  <title>Your CareerConnect reset code</title>
</head>
<body style="margin:0; padding:0; background-color:{SOFT};">
  <!-- Preheader: the preview line shown next to the subject in the inbox list -->
  <div style="display:none; max-height:0; overflow:hidden; opacity:0;">
    Your password reset code is {first} {second}. It expires in {RESET_CODE_TTL_MINUTES} minutes.
  </div>

  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
         bgcolor="{SOFT}" style="background-color:{SOFT};">
    <tr>
      <td align="center" style="padding:32px 16px;">

        <!-- 480px column, same idea as the auth card's max-width -->
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="max-width:480px; font-family:{FONT};">

          <!-- Brand bar: same colours as the sidebar logo -->
          <tr>
            <td bgcolor="{ACCENT}"
                style="background-color:{ACCENT}; border-radius:16px 16px 0 0; padding:20px 32px;
                       font-size:26px; font-weight:700; line-height:1.1; letter-spacing:-0.4px;">
              <span style="color:#ffffff;">Career</span><span style="color:{BRAND_SECOND};">Connect</span>
            </td>
          </tr>

          <!-- Card body -->
          <tr>
            <td bgcolor="{PAPER}"
                style="background-color:{PAPER}; border:1px solid {LINE}; border-top:0;
                       border-radius:0 0 16px 16px; padding:32px; box-shadow:0 4px 24px rgba(15, 23, 42, 0.08);">

              <!-- Icon square with the blue dot, copied from .auth-icon -->
              <table role="presentation" align="center" cellpadding="0" cellspacing="0" border="0"
                     style="margin:0 auto 20px auto;">
                <tr>
                  <td width="48" height="48" align="center" valign="middle" bgcolor="#e3e9ff"
                      style="width:48px; height:48px; border-radius:12px; background-color:#e3e9ff;
                             background-image:linear-gradient(135deg, #e3e9ff, #c6d1fb);">
                    <div style="width:14px; height:14px; border-radius:50%;
                                background-color:{ACCENT}; margin:0 auto;"></div>
                  </td>
                </tr>
              </table>

              <h1 style="margin:0 0 6px 0; text-align:center; font-size:20px; font-weight:700; color:{INK};">
                Reset your password
              </h1>
              <p style="margin:0 0 24px 0; text-align:center; font-size:14px; line-height:1.45; color:{MUTED};">
                Enter this code in CareerConnect to choose a new password.
              </p>

              <!-- The code: large monospace digits, split in two halves for readability -->
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
                <tr>
                  <td align="center" bgcolor="{SOFT}"
                      style="background-color:{SOFT}; border:1px dashed {DASH}; border-radius:10px;
                             padding:20px 12px; font-family:{MONO}; font-size:36px; font-weight:700;
                             line-height:1; letter-spacing:6px; color:{INK}; white-space:nowrap;">
                    {first}&nbsp;{second}
                  </td>
                </tr>
              </table>

              <p style="margin:20px 0 0 0; text-align:center; font-size:14px; line-height:1.45; color:{MUTED};">
                This code expires in <strong style="color:{INK};">{RESET_CODE_TTL_MINUTES} minutes</strong>.
              </p>

              <!-- Divider in the app's border colour -->
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:24px 0;">
                <tr><td style="border-top:1px solid {LINE}; font-size:0; line-height:0;">&nbsp;</td></tr>
              </table>

              <p style="margin:0; text-align:center; font-size:13px; line-height:1.45; color:{MUTED};">
                Didn't ask to reset your password? You can ignore this email.
                Your password won't change unless someone enters this code.
              </p>
            </td>
          </tr>

          <tr>
            <td align="center" style="padding:16px 8px 0 8px; font-size:12px; color:{MUTED};">
              Sent by CareerConnect. Please don't reply to this email.
            </td>
          </tr>
        </table>

      </td>
    </tr>
  </table>
</body>
</html>"""


def send_reset_code(to_email: str, code: str) -> bool:
    """
    Email `code` to `to_email`.

    Returns True if it was emailed, False if SMTP isn't configured and it was
    printed to the console instead. Raises EmailDeliveryError if SMTP is
    configured but sending failed, so the router can decide what to tell the user.
    """
    code = str(code).strip()
    # Digits only: guards against a bug upstream putting something else in the email body
    if not code.isdigit():
        raise ValueError("Reset code must contain digits only")

    first, second = _split_code(code)
    config = _smtp_config()

    # Local fallback: no SMTP credentials -> show the code in the uvicorn console
    if config is None:
        print(
            f"[email_service] SMTP not configured. Reset code for {to_email}: "
            f"{first} {second} (expires in {RESET_CODE_TTL_MINUTES} min)",
            flush=True,
        )
        return False

    message = EmailMessage()
    message["Subject"] = f"Your CareerConnect reset code: {first} {second}"
    message["From"] = formataddr((SENDER_NAME, config["sender"]))
    message["To"] = to_email
    # Plain text first, HTML as the preferred alternative (multipart/alternative)
    message.set_content(_build_text(first, second))
    message.add_alternative(_build_html(first, second), subtype="html")

    host, port = config["host"], config["port"]
    context = ssl.create_default_context()
    try:
        if port == 465:
            # Port 465: TLS from the very first byte
            with smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT_SECONDS, context=context) as server:
                server.login(config["user"], config["password"])
                server.send_message(message)
        else:
            # Port 587: connect in plain text, then upgrade with STARTTLS before logging in
            with smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT_SECONDS) as server:
                server.starttls(context=context)
                server.login(config["user"], config["password"])
                server.send_message(message)
    except (smtplib.SMTPException, OSError) as err:
        # OSError covers DNS failures, refused connections and timeouts
        raise EmailDeliveryError(str(err)) from err

    return True
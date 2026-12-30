"""Outgoing email (verification and password-reset codes) over SMTP.

Configured entirely by environment variables, read at send time so a changed
``.env`` only needs a restart:

  SMTP_HOST       e.g. smtp.gmail.com. Unset = "dev mode": nothing is sent and
                  the code is written to the server log instead.
  SMTP_PORT       587 (STARTTLS, default) or 465 (implicit TLS).
  SMTP_SECURITY   starttls | ssl | none. Default: ssl on port 465, else starttls.
  SMTP_USER       login user (usually the full email address).
  SMTP_PASSWORD   login password / app password.
  SMTP_FROM       From header, e.g. "Security Assistant <no-reply@example.com>".
                  Defaults to SMTP_USER.
  SMTP_TIMEOUT    seconds, default 20.
  APP_NAME        product name used in the email, default "Security Assistant".
"""

from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr

logger = logging.getLogger(__name__)


class EmailNotConfiguredError(RuntimeError):
    pass


class EmailSendError(RuntimeError):
    pass


def smtp_configured() -> bool:
    return bool(os.getenv("SMTP_HOST", "").strip())


def _app_name() -> str:
    return os.getenv("APP_NAME", "").strip() or "Security Assistant"


def _security(port: int) -> str:
    raw = os.getenv("SMTP_SECURITY", "").strip().lower()
    if raw in {"ssl", "tls", "smtps"}:
        return "ssl"
    if raw in {"none", "plain", "off"}:
        return "none"
    if raw == "starttls":
        return "starttls"
    return "ssl" if port == 465 else "starttls"


def _from_header(user: str) -> str:
    raw = os.getenv("SMTP_FROM", "").strip() or user
    name, addr = parseaddr(raw)
    if not addr:
        raise EmailNotConfiguredError("SMTP_FROM (or SMTP_USER) is not set")
    return formataddr((name or _app_name(), addr))


def send_email(to_email: str, subject: str, text_body: str, html_body: str) -> None:
    """Send one email. Raises EmailSendError on any SMTP failure."""
    host = os.getenv("SMTP_HOST", "").strip()
    if not host:
        raise EmailNotConfiguredError("SMTP_HOST is not set")
    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    timeout = float(os.getenv("SMTP_TIMEOUT", "20"))
    security = _security(port)

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = _from_header(user)
    msg["To"] = to_email
    msg["Message-ID"] = make_msgid()
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    context = ssl.create_default_context()
    try:
        if security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                host, port, timeout=timeout, context=context
            )
        else:
            server = smtplib.SMTP(host, port, timeout=timeout)
        with server:
            server.ehlo()
            if security == "starttls":
                server.starttls(context=context)
                server.ehlo()
            if user and password:
                server.login(user, password)
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        logger.exception(
            "[mailer] sending to %s via %s:%s failed", to_email, host, port
        )
        raise EmailSendError(str(e)) from e

    logger.info("[mailer] sent %r to %s", subject, to_email)


_PURPOSE_TEXT = {
    "signup": {
        "subject": "{app}: your verification code",
        "en": "Use this code to finish creating your {app} account:",
        "fa": "برای تکمیل ساخت حساب {app} این کد را وارد کنید:",
    },
    "reset": {
        "subject": "{app}: reset your password",
        "en": "Use this code to reset your {app} password:",
        "fa": "برای بازنشانی رمز عبور {app} این کد را وارد کنید:",
    },
}


def send_code_email(to_email: str, code: str, purpose: str, ttl_minutes: int) -> None:
    """Email a one-time code. Without SMTP configured, log it instead (dev)."""
    if not smtp_configured():
        logger.warning(
            "[mailer] SMTP not configured (dev mode) - %s code for %s is: %s",
            purpose,
            to_email,
            code,
        )
        return

    app = _app_name()
    t = _PURPOSE_TEXT.get(purpose, _PURPOSE_TEXT["signup"])
    subject = t["subject"].format(app=app)
    en = t["en"].format(app=app)
    fa = t["fa"].format(app=app)
    ignore_en = "If you didn't request this, you can ignore this email."
    ignore_fa = "اگر شما این درخواست را نداده‌اید، این ایمیل را نادیده بگیرید."
    expires_en = f"The code expires in {ttl_minutes} minutes."
    expires_fa = f"این کد تا {ttl_minutes} دقیقه معتبر است."

    text_body = (
        f"{en}\n\n    {code}\n\n{expires_en}\n{ignore_en}\n\n"
        f"---\n\n{fa}\n\n    {code}\n\n{expires_fa}\n{ignore_fa}\n"
    )
    html_body = f"""\
<!doctype html>
<html><body style="margin:0;padding:24px;background:#f4f6f8;font-family:-apple-system,Segoe UI,Roboto,Tahoma,sans-serif;color:#0f172a">
  <div style="max-width:480px;margin:0 auto;background:#fff;border-radius:16px;padding:32px;border:1px solid #e2e8f0">
    <h2 style="margin:0 0 16px;font-size:18px">{app}</h2>
    <p style="margin:0 0 16px;font-size:14px;line-height:1.6">{en}</p>
    <div style="font-size:32px;letter-spacing:8px;font-weight:700;text-align:center;padding:16px;background:#f1f5f9;border-radius:12px;font-family:Consolas,monospace">{code}</div>
    <p style="margin:16px 0 0;font-size:12px;color:#64748b">{expires_en} {ignore_en}</p>
    <hr style="border:none;border-top:1px solid #e2e8f0;margin:24px 0">
    <div dir="rtl" style="text-align:right">
      <p style="margin:0 0 8px;font-size:14px;line-height:1.8">{fa}</p>
      <p style="margin:0;font-size:12px;color:#64748b">{expires_fa} {ignore_fa}</p>
    </div>
  </div>
</body></html>
"""
    send_email(to_email, subject, text_body, html_body)

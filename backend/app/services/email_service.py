from __future__ import annotations

import html
import json
import smtplib
import urllib.error
import urllib.request
from email.message import EmailMessage
from typing import Optional

from ..config import settings


class EmailDeliveryError(RuntimeError):
    """Raised when transactional email delivery fails or is unconfigured."""


def resolve_email_provider() -> Optional[str]:
    """Select active email backend: 'resend', 'smtp', or None."""
    pref = (settings.EMAIL_PROVIDER or "auto").strip().lower()
    has_resend = bool(settings.RESEND_API_KEY)
    has_smtp = bool(settings.SMTP_USER and settings.SMTP_PASSWORD)

    if pref == "resend":
        return "resend" if has_resend else None
    if pref == "smtp":
        return "smtp" if has_smtp else None
    if has_resend:
        return "resend"
    if has_smtp:
        return "smtp"
    return None


def _sender_address() -> str:
    return settings.EMAIL_FROM or settings.SMTP_USER or "noreply@agentswarm.dev"


def _send_via_smtp(*, to_email: str, subject: str, html_body: str, text_body: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = _sender_address()
    msg["To"] = to_email
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as server:
            server.ehlo()
            if settings.SMTP_PORT != 465:
                server.starttls()
                server.ehlo()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailDeliveryError(
            "SMTP authentication failed. Check SMTP_USER and your 16-character Gmail App Password."
        ) from exc
    except Exception as exc:
        raise EmailDeliveryError(f"Failed to send email via SMTP: {type(exc).__name__}") from exc


def _send_via_resend(*, to_email: str, subject: str, html_body: str, text_body: str) -> None:
    payload = json.dumps(
        {
            "from": _sender_address(),
            "to": [to_email],
            "subject": subject,
            "html": html_body,
            "text": text_body,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=payload,
        headers={
            "Authorization": f"Bearer {settings.RESEND_API_KEY}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status >= 400:
                raise EmailDeliveryError(f"Resend API returned HTTP {resp.status}")
    except urllib.error.HTTPError as exc:
        raise EmailDeliveryError(f"Resend API error (HTTP {exc.code})") from exc
    except EmailDeliveryError:
        raise
    except Exception as exc:
        raise EmailDeliveryError(f"Failed to send email via Resend: {type(exc).__name__}") from exc


def send_email(*, to_email: str, subject: str, html_body: str, text_body: str) -> None:
    """Send a transactional email via the configured provider (SMTP or Resend)."""
    provider = resolve_email_provider()
    if provider == "resend":
        _send_via_resend(to_email=to_email, subject=subject, html_body=html_body, text_body=text_body)
        return
    if provider == "smtp":
        _send_via_smtp(to_email=to_email, subject=subject, html_body=html_body, text_body=text_body)
        return
    raise EmailDeliveryError(
        "Email delivery is not configured on the server. Set SMTP_USER and SMTP_PASSWORD (Gmail App Password) in backend/.env."
    )


def _render_html_email(
    *,
    heading: str,
    greeting: str,
    body_copy: str,
    button_label: str,
    action_url: str,
    expiry_note: str,
) -> str:
    safe_url = html.escape(action_url, quote=True)
    safe_heading = html.escape(heading)
    safe_greeting = html.escape(greeting)
    safe_body = html.escape(body_copy)
    safe_label = html.escape(button_label)
    safe_expiry = html.escape(expiry_note)
    return f"""\
<!doctype html>
<html lang="en">
  <body style="margin:0;padding:24px;background:#F6F4EF;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#111827;">
    <div style="max-width:520px;margin:0 auto;background:#FFFFFF;border:1px solid #E5E7EB;border-radius:12px;padding:28px;">
      <div style="font-size:15px;font-weight:700;color:#0F766E;margin-bottom:16px;">AgentSwarm</div>
      <h1 style="font-size:20px;margin:0 0 12px;color:#111827;">{safe_heading}</h1>
      <p style="font-size:14px;line-height:1.55;margin:0 0 10px;">{safe_greeting}</p>
      <p style="font-size:14px;line-height:1.55;margin:0 0 22px;color:#374151;">{safe_body}</p>
      <p style="margin:0 0 22px;">
        <a href="{safe_url}" style="display:inline-block;padding:11px 20px;background:#0F766E;color:#FFFFFF;text-decoration:none;border-radius:999px;font-size:14px;font-weight:600;">{safe_label}</a>
      </p>
      <p style="font-size:12px;line-height:1.5;color:#6B7280;margin:0 0 10px;">{safe_expiry}</p>
      <p style="font-size:12px;line-height:1.5;color:#6B7280;margin:0;word-break:break-all;">
        If the button does not work, copy and paste this link into your browser:<br />
        <a href="{safe_url}" style="color:#0F766E;">{safe_url}</a>
      </p>
    </div>
  </body>
</html>"""


def send_verification_email(to_email: str, verify_url: str, full_name: Optional[str] = None) -> None:
    """Send account confirmation email with a 24-hour one-time link."""
    name = (full_name or "").strip()
    greeting = f"Hi {name}," if name else "Hi there,"
    body = "Confirm your email address to activate your AgentSwarm account and access your isolated QA workspace."
    expiry = "This link expires in 24 hours. If you did not create an AgentSwarm account, you can ignore this email."
    html_body = _render_html_email(
        heading="Confirm your email address",
        greeting=greeting,
        body_copy=body,
        button_label="Confirm Email",
        action_url=verify_url,
        expiry_note=expiry,
    )
    text_body = f"{greeting}\n\n{body}\n\nConfirm Email: {verify_url}\n\n{expiry}\n"
    send_email(
        to_email=to_email,
        subject="Confirm your AgentSwarm email",
        html_body=html_body,
        text_body=text_body,
    )


def send_password_reset_email(to_email: str, reset_url: str, full_name: Optional[str] = None) -> None:
    """Send password reset email with a 30-minute one-time link."""
    name = (full_name or "").strip()
    greeting = f"Hi {name}," if name else "Hi there,"
    body = "We received a request to reset your AgentSwarm password. Click the button below to choose a new password."
    expiry = "This link expires in 30 minutes. If you did not request a password reset, you can safely ignore this email."
    html_body = _render_html_email(
        heading="Reset your password",
        greeting=greeting,
        body_copy=body,
        button_label="Reset Password",
        action_url=reset_url,
        expiry_note=expiry,
    )
    text_body = f"{greeting}\n\n{body}\n\nReset Password: {reset_url}\n\n{expiry}\n"
    send_email(
        to_email=to_email,
        subject="Reset your AgentSwarm password",
        html_body=html_body,
        text_body=text_body,
    )

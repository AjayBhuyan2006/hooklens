"""Sending email (only the verification link at the moment).

Three backends, chosen with EMAIL_BACKEND:

* smtp     a real mail server (SMTP_HOST, SMTP_USERNAME...). Use this in production.
* console  prints the message, INCLUDING the link, to the API's terminal. For
           development without a mail server only: anyone who can read the log
           could use the links, so never use it where logs are shared.
* memory   keeps messages in a list. For tests.
"""

import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from urllib.parse import quote

from app.core.config import Settings

logger = logging.getLogger("hooklens.email")


@dataclass
class Outgoing:
    to: str
    subject: str
    text: str


# Messages sent by the "memory" backend (tests read and clear this).
OUTBOX: list[Outgoing] = []


def verification_link(settings: Settings, token: str) -> str:
    return f"{settings.frontend_base_url.rstrip('/')}/verify-email?token={quote(token)}"


def send_verification_email(settings: Settings, *, to: str, token: str) -> None:
    link = verification_link(settings, token)
    hours = settings.email_verification_hours
    text = (
        "Welcome to HookLens.\n\n"
        "Confirm that this email address is yours by opening this link:\n\n"
        f"{link}\n\n"
        f"The link works once and expires in {hours} hours. "
        "If you did not create a HookLens account you can ignore this message.\n"
    )
    deliver(settings, Outgoing(to=to, subject="Confirm your HookLens email address", text=text))


def deliver(settings: Settings, message: Outgoing) -> None:
    """Send one message. Never raises: a mail problem must not break the request
    that triggered it (the user can ask for a new link). The log line names the
    backend and the error type, never the address or the link."""
    try:
        if settings.email_backend == "memory":
            OUTBOX.append(message)
        elif settings.email_backend == "console":
            print(f"\n--- email to {message.to} ---\nSubject: {message.subject}\n\n{message.text}---\n", flush=True)
        else:
            _send_smtp(settings, message)
    except Exception as error:  # noqa: BLE001 - see the docstring
        logger.error("Could not send email (backend=%s): %s", settings.email_backend, type(error).__name__)


def _send_smtp(settings: Settings, message: Outgoing) -> None:
    if not settings.smtp_host:
        raise RuntimeError("SMTP_HOST is not set")
    mail = EmailMessage()
    mail["From"] = settings.email_from
    mail["To"] = message.to
    mail["Subject"] = message.subject
    mail.set_content(message.text)
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        if settings.smtp_starttls:
            server.starttls(context=ssl.create_default_context())  # verifies the server certificate
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password or "")
        server.send_message(mail)

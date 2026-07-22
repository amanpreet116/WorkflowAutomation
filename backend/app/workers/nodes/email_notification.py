"""Real executor for the "email_notification" node type.

Config shape:

    {
        "to": "recipient@example.com",
        "subject": "Summary: {{ai_1.message}}",
        "body": "{{ai_1.message}}"
    }

The email subject and body support the same ``{{node_id.field}}`` templating as
``http_request`` nodes. This executor sends mail via SMTP using environment
variables configured in ``app.core.config.Settings``. For local development,
point this at a sandbox SMTP service such as MailHog / Mailpit / Mailtrap so the
app can send email without delivering real messages.
"""

from __future__ import annotations

import re
import smtplib
import socket
from email.message import EmailMessage
from typing import Any

from app.core.config import settings
from app.workers.nodes.http_request import render


class EmailNodeError(Exception):
    """Raised when an email send cannot complete.

    ``output`` carries the partial email metadata. ``transient`` is truthy when
    the failure should be retried by the executor, otherwise the node fails
    permanently.
    """

    def __init__(self, message: str, output: dict[str, Any] | None = None, *, transient: bool = False):
        super().__init__(message)
        self.output = output or {}
        self.transient = transient


def _recipient_list(value: Any, upstream_outputs: dict[str, Any]) -> list[str]:
    rendered = render(value, upstream_outputs)
    if isinstance(rendered, str):
        recipients = [recipient.strip() for recipient in rendered.replace(";", ",").split(",") if recipient.strip()]
        return recipients
    if isinstance(rendered, list):
        return [str(item).strip() for item in rendered if str(item).strip()]
    return []


def _render_header(value: Any, upstream_outputs: dict[str, Any], name: str) -> str:
    rendered = render(value, upstream_outputs)
    if rendered is None:
        return ""
    return str(rendered)


def execute(
    node_config: dict[str, Any],
    upstream_outputs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send an email notification using the configured SMTP backend."""
    upstream_outputs = upstream_outputs or {}
    node_config = node_config or {}

    to_list = _recipient_list(node_config.get("to"), upstream_outputs)
    if not to_list:
        raise EmailNodeError(
            "Email Notification node has no recipient configured.",
            transient=False,
        )

    subject = _render_header(node_config.get("subject"), upstream_outputs, "subject").strip()
    if not subject:
        raise EmailNodeError(
            "Email Notification node has no subject configured.",
            transient=False,
        )

    body = render(node_config.get("body") or "", upstream_outputs)
    body_text = "" if body is None else str(body)

    msg = EmailMessage()
    msg["From"] = settings.SMTP_FROM_ADDRESS
    msg["To"] = ", ".join(to_list)
    msg["Subject"] = subject
    msg.set_content(body_text)

    send_output = {
        "to": to_list,
        "subject": subject,
        "body": body_text,
        "smtp_host": settings.SMTP_HOST,
        "smtp_port": settings.SMTP_PORT,
    }

    try:
        if settings.SMTP_USE_TLS:
            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=30) as smtp:
                smtp.ehlo()
                smtp.starttls()
                smtp.ehlo()
                if settings.SMTP_USERNAME:
                    smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD or "")
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=30) as smtp:
                if settings.SMTP_USERNAME:
                    smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD or "")
                smtp.send_message(msg)
    except smtplib.SMTPRecipientsRefused as exc:
        raise EmailNodeError(
            f"Email recipients refused: {exc}",
            output={**send_output, "error": str(exc)},
            transient=False,
        ) from exc
    except (smtplib.SMTPAuthenticationError, smtplib.SMTPDataError, smtplib.SMTPNotSupportedError) as exc:
        raise EmailNodeError(
            f"Email send failed: {exc}",
            output={**send_output, "error": str(exc)},
            transient=False,
        ) from exc
    except (smtplib.SMTPException, socket.timeout, OSError) as exc:
        raise EmailNodeError(
            f"Email send failed: {exc}",
            output={**send_output, "error": str(exc)},
            transient=True,
        ) from exc

    send_output["status"] = "sent"
    return send_output

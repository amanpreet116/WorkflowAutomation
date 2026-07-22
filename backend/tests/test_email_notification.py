"""Unit tests for the Email Notification node executor."""

from __future__ import annotations

from unittest import mock

import pytest

from app.workers.nodes.email_notification import EmailNodeError, execute


class DummySMTP:
    def __init__(self, host, port, timeout):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.sent = False
        self.logged_in = False

    def ehlo(self):
        pass

    def starttls(self):
        pass

    def login(self, username, password):
        if username != "user" or password != "pass":
            raise Exception("auth failed")
        self.logged_in = True

    def send_message(self, msg):
        self.sent = True
        self.message = msg

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_render_subject_body_and_send(monkeypatch):
    smtp = DummySMTP("smtp.example.com", 587, timeout=30)
    monkeypatch.setattr("smtplib.SMTP", lambda host, port, timeout=30: smtp)

    output = execute(
        {
            "to": "alice@example.com",
            "subject": "Summary: {{ai_1.text}}",
            "body": "Here is the summary:\n\n{{ai_1.text}}",
        },
        {"ai_1": {"text": "Hello from AI."}},
    )

    assert output["status"] == "sent"
    assert output["to"] == ["alice@example.com"]
    assert "Summary: Hello from AI." in output["subject"]
    assert "Hello from AI." in output["body"]
    assert smtp.sent is True
    assert smtp.message["To"] == "alice@example.com"
    assert smtp.message["Subject"] == "Summary: Hello from AI."


def test_missing_recipient_fails():
    with pytest.raises(EmailNodeError, match="no recipient"):
        execute({"subject": "hi", "body": "hello"}, {})


def test_missing_subject_fails():
    with pytest.raises(EmailNodeError, match="no subject"):
        execute({"to": "bob@example.com", "body": "hello"}, {})


def test_transient_smtp_error_raises_transient(monkeypatch):
    class TransientSMTP(DummySMTP):
        def send_message(self, msg):
            raise OSError("connection lost")

    monkeypatch.setattr("smtplib.SMTP", lambda host, port, timeout=30: TransientSMTP(host, port, timeout))

    with pytest.raises(EmailNodeError) as exc_info:
        execute({"to": "alice@example.com", "subject": "hi", "body": "hello"}, {})

    assert exc_info.value.transient is True


def test_permanent_recipient_failure_raises(monkeypatch):
    class BadRecipientSMTP(DummySMTP):
        def send_message(self, msg):
            raise smtplib.SMTPRecipientsRefused({"alice@example.com": (550, b"rejected")})

    import smtplib

    monkeypatch.setattr("smtplib.SMTP", lambda host, port, timeout=30: BadRecipientSMTP(host, port, timeout))

    with pytest.raises(EmailNodeError) as exc_info:
        execute({"to": "alice@example.com", "subject": "hi", "body": "hello"}, {})

    assert exc_info.value.transient is False

import smtplib
from unittest.mock import ANY, MagicMock, Mock

import pytest

from app.core.config import Settings
from app.services.email_delivery import (
    EmailDeliveryError,
    EmailDeliveryService,
)


def make_settings(port=465):
    return Settings(
        _env_file=None,
        smtp_host="mail.privateemail.com",
        smtp_port=port,
        smtp_username="info@nowvglobal.com",
        smtp_password="test-only-secret",
        email_from="info@nowvglobal.com",
        email_from_name="NowV",
        frontend_url="http://localhost:5173",
    )


def make_smtp_mock(monkeypatch, name):
    client = MagicMock()
    manager = MagicMock()
    manager.__enter__.return_value = client
    client.send_message.return_value = {}
    constructor = Mock(return_value=manager)

    monkeypatch.setattr(
        "app.services.email_delivery.smtplib." + name,
        constructor,
    )
    return client, constructor


def test_verification_email_uses_implicit_ssl_on_port_465(monkeypatch):
    client, constructor = make_smtp_mock(monkeypatch, "SMTP_SSL")
    service = EmailDeliveryService(make_settings(465))

    service.send_verification_email(
        recipient="customer@example.com",
        token="abc&other=123",
    )

    constructor.assert_called_once_with(
        "mail.privateemail.com", 465, timeout=15, context=ANY
    )
    client.login.assert_called_once_with(
        "info@nowvglobal.com", "test-only-secret"
    )

    message = client.send_message.call_args.args[0]
    assert message["To"] == "customer@example.com"
    assert message["From"] == "NowV <info@nowvglobal.com>"
    assert message["Subject"] == "Verify your NowV email address"

    plain = message.get_body(preferencelist=("plain",)).get_content()
    html = message.get_body(preferencelist=("html",)).get_content()

    assert "abc%26other%3D123" in plain
    assert "abc%26other%3D123" in html
    assert "30 minutes" in plain


def test_verification_email_uses_starttls_on_port_587(monkeypatch):
    client, constructor = make_smtp_mock(monkeypatch, "SMTP")
    service = EmailDeliveryService(make_settings(587))

    service.send_verification_email(
        recipient="customer@example.com",
        token="test-token",
    )

    constructor.assert_called_once_with(
        "mail.privateemail.com", 587, timeout=15
    )
    client.ehlo.assert_called()
    client.starttls.assert_called_once_with(context=ANY)
    client.login.assert_called_once_with(
        "info@nowvglobal.com", "test-only-secret"
    )
    client.send_message.assert_called_once()


def test_smtp_authentication_failure_returns_safe_error(monkeypatch):
    client, _ = make_smtp_mock(monkeypatch, "SMTP_SSL")
    client.login.side_effect = smtplib.SMTPAuthenticationError(
        535, b"Authentication failed"
    )
    service = EmailDeliveryService(make_settings())

    with pytest.raises(
        EmailDeliveryError,
        match="Unable to send the verification email",
    ) as error:
        service.send_verification_email(
            recipient="customer@example.com",
            token="test-token",
        )

    assert "test-only-secret" not in str(error.value)


def test_refused_recipient_returns_delivery_error(monkeypatch):
    client, _ = make_smtp_mock(monkeypatch, "SMTP_SSL")
    client.send_message.return_value = {
        "customer@example.com": (550, b"Mailbox unavailable")
    }
    service = EmailDeliveryService(make_settings())

    with pytest.raises(EmailDeliveryError, match="recipient was refused"):
        service.send_verification_email(
            recipient="customer@example.com",
            token="test-token",
        )


def test_missing_email_configuration_fails_without_smtp_connection():
    service = EmailDeliveryService(Settings(_env_file=None))

    with pytest.raises(EmailDeliveryError, match="not configured"):
        service.send_verification_email(
            recipient="customer@example.com",
            token="test-token",
        )


def test_verification_email_uses_resend_api_without_smtp(monkeypatch):
    from unittest.mock import Mock

    config = Settings(
        _env_file=None,
        resend_api_key="test-resend-secret",
        email_from="info@nowvglobal.com",
        email_from_name="NowV",
        frontend_url="http://localhost:5173",
    )
    response = Mock()
    response.raise_for_status.return_value = None
    post = Mock(return_value=response)
    monkeypatch.setattr("app.services.email_delivery.httpx.post", post)

    EmailDeliveryService(config).send_verification_email(
        recipient="customer@example.com",
        token="abc&other=123",
    )

    args, kwargs = post.call_args
    assert args == ("https://api.resend.com/emails",)
    assert kwargs["headers"]["Authorization"] == "Bearer test-resend-secret"
    assert kwargs["json"]["to"] == ["customer@example.com"]
    assert "abc%26other%3D123" in kwargs["json"]["text"]
    assert "abc%26other%3D123" in kwargs["json"]["html"]


def test_resend_failure_returns_safe_delivery_error(monkeypatch):
    import httpx
    from unittest.mock import Mock

    config = Settings(
        _env_file=None,
        resend_api_key="test-resend-secret",
        email_from="info@nowvglobal.com",
        frontend_url="http://localhost:5173",
    )
    request = httpx.Request("POST", "https://api.resend.com/emails")
    response = httpx.Response(401, request=request)
    post = Mock(side_effect=httpx.HTTPStatusError(
        "Unauthorized: test-resend-secret",
        request=request,
        response=response,
    ))
    monkeypatch.setattr("app.services.email_delivery.httpx.post", post)

    with pytest.raises(
        EmailDeliveryError,
        match="Unable to send the verification email",
    ) as error:
        EmailDeliveryService(config).send_verification_email(
            recipient="customer@example.com",
            token="test-token",
        )

    assert "test-resend-secret" not in str(error.value)

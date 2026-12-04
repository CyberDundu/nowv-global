from __future__ import annotations

import smtplib
import ssl

import certifi
import httpx

from email.message import EmailMessage
from email.utils import formataddr
from urllib.parse import quote

from app.core.config import Settings


class EmailDeliveryError(RuntimeError):
    """Raised when a transactional email cannot be delivered."""


class EmailDeliveryService:
    """Send NowV transactional emails through an authenticated SMTP server."""

    def __init__(self, config: Settings) -> None:
        self.config = config

    def send_verification_email(self, *, recipient: str, token: str) -> None:
        if not self.config.email_delivery_configured:
            raise EmailDeliveryError(
                "Email delivery is not configured."
            )

        if self.config.smtp_port not in {465, 587}:
            raise EmailDeliveryError(
                "SMTP port must be 465 or 587."
            )

        verification_url = (
            self.config.frontend_url.rstrip("/")
            + "/#verify-email?token="
            + quote(token, safe="")
        )

        message = EmailMessage()
        message["Subject"] = "Verify your NowV email address"
        message["From"] = formataddr(
            (self.config.email_from_name, self.config.email_from)
        )
        message["To"] = recipient

        message.set_content(
            "Welcome to NowV!\n\n"
            "Please verify your email address by opening this link:\n\n"
            f"{verification_url}\n\n"
            "This verification link expires in 30 minutes and can only "
            "be used once.\n\n"
            "If you did not create a NowV account, you can ignore this email.\n\n"
            "NowV"
        )

        message.add_alternative(
            f"""\
<!doctype html>
<html lang="en">
  <body style="margin:0;padding:32px;background:#f7f7f5;
               font-family:Arial,sans-serif;color:#202020;">
    <div style="max-width:520px;margin:auto;padding:32px;
                background:#ffffff;border-radius:16px;">
      <h1 style="margin-top:0;">Welcome to NowV</h1>
      <p>Thanks for creating your NowV account.</p>
      <p>Please verify your email address to activate your account.</p>
      <p style="margin:28px 0;">
        <a href="{verification_url}"
           style="display:inline-block;padding:14px 24px;
                  background:#F47721;color:#ffffff;
                  text-decoration:none;border-radius:10px;
                  font-weight:bold;">
          Verify my email
        </a>
      </p>
      <p style="font-size:13px;color:#666666;">
        This link expires in 30 minutes and can only be used once.
      </p>
      <p style="font-size:13px;color:#666666;">
        If you did not create a NowV account, you can ignore this email.
      </p>
      <p>NowV</p>
    </div>
  </body>
</html>
""",
            subtype="html",
        )

        if self.config.resend_api_key is not None:
            try:
                response = httpx.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": (
                            "Bearer "
                            + self.config.resend_api_key.get_secret_value()
                        ),
                        "Content-Type": "application/json",
                    },
                    json={
                        "from": formataddr(
                            (self.config.email_from_name, self.config.email_from)
                        ),
                        "to": [recipient],
                        "subject": message["Subject"],
                        "text": message.get_body(
                            preferencelist=("plain",)
                        ).get_content(),
                        "html": message.get_body(
                            preferencelist=("html",)
                        ).get_content(),
                    },
                    timeout=15,
                )
                response.raise_for_status()
                return
            except httpx.HTTPError as exc:
                raise EmailDeliveryError(
                    "Unable to send the verification email."
                ) from exc

        if self.config.smtp_port not in {465, 587}:
            raise EmailDeliveryError("SMTP port must be 465 or 587.")

        context = ssl.create_default_context(cafile=certifi.where())

        try:
            if self.config.smtp_port == 465:
                with smtplib.SMTP_SSL(
                    self.config.smtp_host,
                    self.config.smtp_port,
                    timeout=15,
                    context=context,
                ) as client:
                    client.login(
                        self.config.smtp_username,
                        self.config.smtp_password.get_secret_value(),
                    )
                    refused = client.send_message(message)
            else:
                with smtplib.SMTP(
                    self.config.smtp_host,
                    self.config.smtp_port,
                    timeout=15,
                ) as client:
                    client.ehlo()
                    client.starttls(context=context)
                    client.ehlo()
                    client.login(
                        self.config.smtp_username,
                        self.config.smtp_password.get_secret_value(),
                    )
                    refused = client.send_message(message)

            if refused:
                raise EmailDeliveryError(
                    "The verification email recipient was refused."
                )

        except (OSError, smtplib.SMTPException) as exc:
            raise EmailDeliveryError(
                "Unable to send the verification email."
            ) from exc

import logging
import smtplib
from email.message import EmailMessage
from typing import Optional

from langchain_core.tools import tool

from ci_triage_agent.config import settings

logger = logging.getLogger(__name__)


@tool
def send_rca_email(
    subject: str,
    body: str,
    recipient: Optional[str] = None,
) -> str:
    """Send an incident Root Cause Analysis (RCA) email report via SMTP.

    Args:
        subject: Concise email subject line (e.g., '[CI Failure] backend-api #142 - 500 Internal Server Error').
        body: Plain-text RCA report containing root cause, suspect commit, evidence, and recommended fix.
        recipient: Target email address. Defaults to ALERT_RECIPIENT from environment configuration.
    """
    to_address = (recipient or settings.alert_recipient).strip()
    if not to_address:
        return "Email Error: No recipient email provided and ALERT_RECIPIENT is not configured."

    msg = EmailMessage()
    msg["Subject"] = subject.strip()
    msg["From"] = settings.smtp_user
    msg["To"] = to_address
    msg.set_content(body.strip())

    try:
        if settings.smtp_port == 465:
            with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15) as server:
                server.login(settings.smtp_user, settings.smtp_password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(settings.smtp_user, settings.smtp_password)
                server.send_message(msg)

        logger.info("RCA email sent to %s with subject '%s'", to_address, subject)
        return f"Success: RCA email sent to {to_address} with subject '{subject}'."

    except smtplib.SMTPAuthenticationError:
        logger.error("SMTP authentication failed for user %s", settings.smtp_user)
        return "Email Error: SMTP authentication failed. Check SMTP_USER and SMTP_PASSWORD (or App Password)."
    except smtplib.SMTPException as exc:
        logger.error("SMTP error while sending email: %s", exc)
        return f"Email SMTP Error: {exc}"
    except OSError as exc:
        logger.error("Network error connecting to SMTP host %s:%s: %s", settings.smtp_host, settings.smtp_port, exc)
        return f"Email Connection Error: Could not reach {settings.smtp_host}:{settings.smtp_port} ({exc})."
    except Exception as exc:
        logger.exception("Unexpected error in send_rca_email")
        return f"Unexpected Email Tool Error: {exc}"
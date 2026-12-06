import logging
import smtplib
from email.message import EmailMessage
from typing import Optional

from ci_triage_agent.config import get_settings
from ci_triage_agent.errors import EmailError

logger = logging.getLogger(__name__)

SMTP_TIMEOUT = 15


def send_rca_email(subject: str, body: str, recipient: Optional[str] = None) -> str:
    """Send a plain-text RCA email via SMTP and return the recipient address.

    ``recipient`` defaults to ALERT_RECIPIENT. Raises ``EmailError`` on failure.
    """
    settings = get_settings()
    to_address = (recipient or settings.alert_recipient).strip()
    if not to_address:
        raise EmailError("No recipient provided and ALERT_RECIPIENT is not configured.")

    msg = EmailMessage()
    msg["Subject"] = subject.strip()
    msg["From"] = settings.smtp_user
    msg["To"] = to_address
    msg.set_content(body.strip())

    try:
        if settings.smtp_port == 465:
            with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=SMTP_TIMEOUT) as server:
                server.login(settings.smtp_user, settings.smtp_password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=SMTP_TIMEOUT) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(settings.smtp_user, settings.smtp_password)
                server.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailError(
            "SMTP authentication failed. Check SMTP_USER and SMTP_PASSWORD (or app password)."
        ) from exc
    except smtplib.SMTPException as exc:
        raise EmailError(f"SMTP error: {exc}") from exc
    except OSError as exc:
        raise EmailError(
            f"Could not reach {settings.smtp_host}:{settings.smtp_port} ({exc})."
        ) from exc

    logger.info("RCA email sent to %s with subject '%s'", to_address, subject)
    return to_address

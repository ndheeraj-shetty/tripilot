import asyncio
import html
import logging
import re
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any, Dict, List, Optional
from uuid import UUID

import aiosmtplib
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domain.models.models import EmailNotificationLog, Notification, User
from app.repositories.config_repo import ConfigurationRepository

logger = logging.getLogger(__name__)

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

SUBJECT_TRAINING_COMPLETED = "TrainPilot - Model Training Completed Successfully"
SUBJECT_TEST_EMAIL = "TrainPilot - Test Email Notification"


def is_valid_email(email: Optional[str]) -> bool:
    if not email or not isinstance(email, str):
        return False
    return bool(EMAIL_REGEX.match(email.strip()))


def format_duration(start_time: Optional[datetime], end_time: Optional[datetime]) -> str:
    if not start_time or not end_time:
        return "N/A"
    # Normalize naive vs aware datetimes if needed
    if start_time.tzinfo is None:
        start_time = start_time.replace(tzinfo=timezone.utc)
    if end_time.tzinfo is None:
        end_time = end_time.replace(tzinfo=timezone.utc)
    total_seconds = max(0, int((end_time - start_time).total_seconds()))
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m {seconds}s"
    if minutes > 0:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"


def render_training_completed_html(
    *,
    project_name: str,
    model_name: str,
    completion_status: str,
    duration_str: str,
    checkpoint_info: str,
    completed_at_str: str,
    system_action: str,
    expected_action_time: str,
    session_id: str,
) -> str:
    action_label = system_action.upper() if system_action else "NONE"
    action_badge_color = "#f59e0b" if action_label in {"SHUTDOWN", "SLEEP", "HIBERNATE"} else "#64748b"
    safe = {
        "project_name": html.escape(project_name),
        "model_name": html.escape(model_name),
        "completion_status": html.escape(completion_status),
        "duration_str": html.escape(duration_str),
        "checkpoint_info": html.escape(checkpoint_info),
        "completed_at_str": html.escape(completed_at_str),
        "system_action": html.escape(action_label),
        "expected_action_time": html.escape(expected_action_time),
        "session_id": html.escape(session_id),
    }

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{SUBJECT_TRAINING_COMPLETED}</title>
</head>
<body style="margin:0;padding:0;background-color:#0f172a;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#e2e8f0;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#0f172a;padding:32px 16px;">
    <tr>
      <td align="center">
        <table role="presentation" width="620" cellspacing="0" cellpadding="0" style="max-width:620px;width:100%;background-color:#1e293b;border:1px solid #334155;border-radius:16px;overflow:hidden;">
          <tr>
            <td style="background:linear-gradient(135deg,#1d4ed8,#0f172a);padding:28px 32px;border-bottom:1px solid #334155;">
              <div style="font-size:12px;font-weight:700;letter-spacing:1.6px;text-transform:uppercase;color:#93c5fd;">TrainPilot Automation</div>
              <h1 style="margin:8px 0 0 0;font-size:22px;line-height:1.3;color:#ffffff;">Model Training Completed Successfully</h1>
              <p style="margin:6px 0 0 0;font-size:13px;color:#cbd5e1;">Session ID: <span style="font-family:monospace;color:#e2e8f0;">{safe["session_id"]}</span></p>
            </td>
          </tr>
          <tr>
            <td style="padding:28px 32px;">
              <p style="margin:0 0 20px 0;font-size:14px;line-height:1.6;color:#cbd5e1;">
                Your training run has finished and post-training checkpointing and reporting have completed.
              </p>
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#0f172a;border:1px solid #334155;border-radius:12px;">
                <tr>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;color:#94a3b8;width:42%;">Project Name</td>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;font-weight:600;color:#ffffff;">{safe["project_name"]}</td>
                </tr>
                <tr>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;color:#94a3b8;">Model Name</td>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;font-weight:600;color:#ffffff;">{safe["model_name"]}</td>
                </tr>
                <tr>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;color:#94a3b8;">Completion Status</td>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;font-weight:700;color:#34d399;">{safe["completion_status"]}</td>
                </tr>
                <tr>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;color:#94a3b8;">Training Duration</td>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;color:#e2e8f0;font-family:monospace;">{safe["duration_str"]}</td>
                </tr>
                <tr>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;color:#94a3b8;">Final Checkpoint</td>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;color:#e2e8f0;font-family:monospace;">{safe["checkpoint_info"]}</td>
                </tr>
                <tr>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;color:#94a3b8;">Completed At</td>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;color:#e2e8f0;">{safe["completed_at_str"]}</td>
                </tr>
                <tr>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;color:#94a3b8;">Configured System Action</td>
                  <td style="padding:14px 18px;border-bottom:1px solid #1e293b;font-size:13px;font-weight:700;color:{action_badge_color};">{safe["system_action"]}</td>
                </tr>
                <tr>
                  <td style="padding:14px 18px;font-size:13px;color:#94a3b8;">Expected Time Until Action</td>
                  <td style="padding:14px 18px;font-size:13px;color:#e2e8f0;font-family:monospace;">{safe["expected_action_time"]}</td>
                </tr>
              </table>
            </td>
          </tr>
          <tr>
            <td style="padding:18px 32px;background-color:#0f172a;border-top:1px solid #334155;font-size:12px;color:#64748b;text-align:center;">
              Sent automatically by TrainPilot (Zombie Run Cost Killer) &bull; Local ML Training Automation
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def render_test_email_html(recipient_email: str) -> str:
    safe_email = html.escape(recipient_email)
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8" /><title>{SUBJECT_TEST_EMAIL}</title></head>
<body style="margin:0;padding:32px 16px;background-color:#0f172a;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#e2e8f0;">
  <table role="presentation" width="560" align="center" cellspacing="0" cellpadding="0" style="max-width:560px;width:100%;background-color:#1e293b;border:1px solid #334155;border-radius:16px;overflow:hidden;">
    <tr>
      <td style="background:linear-gradient(135deg,#1d4ed8,#0f172a);padding:24px 28px;border-bottom:1px solid #334155;">
        <div style="font-size:11px;font-weight:700;letter-spacing:1.5px;text-transform:uppercase;color:#93c5fd;">TrainPilot Automation</div>
        <h2 style="margin:8px 0 0 0;font-size:20px;color:#ffffff;">SMTP Configuration Verified</h2>
      </td>
    </tr>
    <tr>
      <td style="padding:24px 28px;font-size:14px;line-height:1.6;color:#cbd5e1;">
        <p style="margin:0 0 12px 0;">This is a test notification from <strong>TrainPilot</strong>.</p>
        <p style="margin:0 0 12px 0;">Recipient: <span style="font-family:monospace;color:#ffffff;">{safe_email}</span></p>
        <p style="margin:0;font-size:12px;color:#94a3b8;">Sent at {html.escape(now_str)}</p>
      </td>
    </tr>
  </table>
</body>
</html>"""


class EmailNotificationService:
    def get_smtp_status(self) -> Dict[str, Any]:
        configured = bool(settings.SMTP_USER and settings.SMTP_PASSWORD)
        return {
            "configured": configured,
            "smtp_host": settings.SMTP_HOST,
            "smtp_port": settings.SMTP_PORT,
            "smtp_use_tls": settings.SMTP_USE_TLS,
            "from_email": settings.SMTP_FROM_EMAIL or settings.SMTP_USER or "",
            "from_name": settings.SMTP_FROM_NAME,
        }

    async def get_owner_email(self, db: AsyncSession, project_id: Optional[UUID] = None) -> Optional[str]:
        config_repo = ConfigurationRepository(db)
        owner_cfg = await config_repo.get_by_key("owner_email")
        if owner_cfg and isinstance(owner_cfg.value, str) and owner_cfg.value.strip():
            return owner_cfg.value.strip()

        if settings.OWNER_EMAIL and settings.OWNER_EMAIL.strip():
            return settings.OWNER_EMAIL.strip()

        result = await db.execute(
            select(User.email)
            .where(User.is_active == True)
            .order_by(User.is_superuser.desc(), User.created_at.asc())
            .limit(1)
        )
        return result.scalars().first()

    async def has_sent_completion_email(self, db: AsyncSession, session_id: UUID) -> bool:
        return await self.has_sent_notification_type(db, session_id, "TRAINING_COMPLETED")

    async def has_sent_notification_type(
        self, db: AsyncSession, session_id: UUID, notification_type: str
    ) -> bool:
        result = await db.execute(
            select(EmailNotificationLog.id).where(
                EmailNotificationLog.session_id == session_id,
                EmailNotificationLog.notification_type == notification_type,
                EmailNotificationLog.status == "SENT",
            ).limit(1)
        )
        return result.scalars().first() is not None

    async def _send_smtp_message(self, recipient_email: str, subject: str, text_body: str, html_body: str) -> None:
        from_email = settings.SMTP_FROM_EMAIL or settings.SMTP_USER
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = f"{settings.SMTP_FROM_NAME} <{from_email}>"
        msg["To"] = recipient_email
        msg.set_content(text_body)
        msg.add_alternative(html_body, subtype="html")

        use_implicit_tls = settings.SMTP_PORT == 465
        smtp_password = settings.SMTP_PASSWORD.replace(" ", "") if settings.SMTP_PASSWORD else settings.SMTP_PASSWORD

        await asyncio.wait_for(
            aiosmtplib.send(
                msg,
                hostname=settings.SMTP_HOST,
                port=settings.SMTP_PORT,
                use_tls=use_implicit_tls,
                start_tls=False if use_implicit_tls else settings.SMTP_USE_TLS,
                username=settings.SMTP_USER,
                password=smtp_password,
                timeout=settings.SMTP_TIMEOUT_SEC,
            ),
            timeout=settings.SMTP_TIMEOUT_SEC + 2,
        )

    async def send_training_completed_email(
        self,
        db: AsyncSession,
        *,
        session_id: UUID,
        project_id: Optional[UUID],
        project_name: str,
        model_name: str,
        completion_status: str,
        duration_str: str,
        checkpoint_info: str,
        completed_at_str: str,
        system_action: str,
        shutdown_delay_sec: Optional[int],
        recipient_email: Optional[str] = None,
    ) -> Dict[str, Any]:
        # Prevent duplicate emails for the same training run
        if await self.has_sent_completion_email(db, session_id):
            logger.info(f"Duplicate completion email skipped for session {session_id}.")
            return {
                "status": "SKIPPED",
                "session_id": str(session_id),
                "message": "Completion email already sent for this session.",
            }

        target_email = recipient_email or await self.get_owner_email(db, project_id=project_id)
        expected_action_time = (
            f"{shutdown_delay_sec} seconds"
            if system_action and system_action.upper() != "NONE" and shutdown_delay_sec is not None
            else "N/A (Auto-action disabled)"
        )

        log_entry = EmailNotificationLog(
            session_id=session_id,
            project_id=project_id,
            recipient_email=target_email or "",
            subject=SUBJECT_TRAINING_COMPLETED,
            notification_type="TRAINING_COMPLETED",
            system_action=system_action,
            shutdown_delay_sec=shutdown_delay_sec,
            status="PENDING",
        )
        db.add(log_entry)
        await db.commit()
        await db.refresh(log_entry)

        if not is_valid_email(target_email):
            err = f"Invalid or missing recipient email address: '{target_email or ''}'."
            logger.error(err)
            log_entry.status = "FAILED"
            log_entry.error_message = err
            await db.commit()
            return {"status": "FAILED", "log_id": str(log_entry.id), "error": err}

        if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
            err = "SMTP credentials (SMTP_USER / SMTP_PASSWORD) are not configured."
            logger.error(err)
            log_entry.status = "FAILED"
            log_entry.error_message = err
            await db.commit()
            return {"status": "FAILED", "log_id": str(log_entry.id), "error": err}

        html_body = render_training_completed_html(
            project_name=project_name,
            model_name=model_name,
            completion_status=completion_status,
            duration_str=duration_str,
            checkpoint_info=checkpoint_info,
            completed_at_str=completed_at_str,
            system_action=system_action,
            expected_action_time=expected_action_time,
            session_id=str(session_id),
        )
        text_body = (
            f"TrainPilot - Model Training Completed Successfully\n\n"
            f"Project: {project_name}\n"
            f"Model: {model_name}\n"
            f"Status: {completion_status}\n"
            f"Duration: {duration_str}\n"
            f"Checkpoint: {checkpoint_info}\n"
            f"Completed At: {completed_at_str}\n"
            f"System Action: {system_action}\n"
            f"Expected Time Until Action: {expected_action_time}\n"
        )

        try:
            await self._send_smtp_message(target_email, SUBJECT_TRAINING_COMPLETED, text_body, html_body)
            log_entry.status = "SENT"
            log_entry.sent_at = datetime.now(timezone.utc)
            db.add(
                Notification(
                    session_id=session_id,
                    title=SUBJECT_TRAINING_COMPLETED,
                    message=f"Email notification sent to {target_email}. Scheduled action: {system_action}.",
                    channel="EMAIL",
                    status="SENT",
                )
            )
            await db.commit()
            logger.info(f"Training completion email sent to {target_email} for session {session_id}.")
            return {
                "status": "SENT",
                "log_id": str(log_entry.id),
                "recipient_email": target_email,
                "sent_at": log_entry.sent_at.isoformat() if log_entry.sent_at else None,
            }
        except aiosmtplib.SMTPAuthenticationError as e:
            err = f"SMTP authentication failed: {e}"
        except asyncio.TimeoutError:
            err = f"SMTP connection timed out after {settings.SMTP_TIMEOUT_SEC}s."
        except aiosmtplib.SMTPException as e:
            err = f"SMTP error: {e}"
        except Exception as e:
            err = f"Unexpected error sending email: {e}"

        logger.error(f"Failed to send training completion email for session {session_id}: {err}")
        log_entry.status = "FAILED"
        log_entry.error_message = err
        await db.commit()
        return {"status": "FAILED", "log_id": str(log_entry.id), "recipient_email": target_email, "error": err}

    async def send_test_email(self, db: AsyncSession, recipient_email: Optional[str] = None) -> Dict[str, Any]:
        target_email = recipient_email or await self.get_owner_email(db)
        log_entry = EmailNotificationLog(
            session_id=None,
            project_id=None,
            recipient_email=target_email or "",
            subject=SUBJECT_TEST_EMAIL,
            notification_type="TEST_EMAIL",
            system_action="NONE",
            status="PENDING",
        )
        db.add(log_entry)
        await db.commit()
        await db.refresh(log_entry)

        if not is_valid_email(target_email):
            err = f"Invalid or missing recipient email address: '{target_email or ''}'."
            log_entry.status = "FAILED"
            log_entry.error_message = err
            await db.commit()
            return {"status": "FAILED", "log_id": str(log_entry.id), "error": err}

        if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
            err = "SMTP credentials (SMTP_USER / SMTP_PASSWORD) are not configured in backend environment variables."
            log_entry.status = "FAILED"
            log_entry.error_message = err
            await db.commit()
            return {"status": "FAILED", "log_id": str(log_entry.id), "error": err}

        html_body = render_test_email_html(target_email)
        text_body = f"TrainPilot Test Email\n\nSMTP configuration verified for {target_email}."
        try:
            await self._send_smtp_message(target_email, SUBJECT_TEST_EMAIL, text_body, html_body)
            log_entry.status = "SENT"
            log_entry.sent_at = datetime.now(timezone.utc)
            await db.commit()
            return {
                "status": "SENT",
                "log_id": str(log_entry.id),
                "recipient_email": target_email,
                "sent_at": log_entry.sent_at.isoformat() if log_entry.sent_at else None,
            }
        except aiosmtplib.SMTPAuthenticationError as e:
            err = f"SMTP authentication failed: {e}"
        except asyncio.TimeoutError:
            err = f"SMTP connection timed out after {settings.SMTP_TIMEOUT_SEC}s."
        except aiosmtplib.SMTPException as e:
            err = f"SMTP error: {e}"
        except Exception as e:
            err = f"Unexpected error sending test email: {e}"

        log_entry.status = "FAILED"
        log_entry.error_message = err
        await db.commit()
        return {"status": "FAILED", "log_id": str(log_entry.id), "recipient_email": target_email, "error": err}

    async def send_failure_or_anomaly_email(
        self,
        db: AsyncSession,
        *,
        session_id: UUID,
        project_id: Optional[UUID],
        project_name: str,
        model_name: str,
        notification_type: str,
        alert_title: str,
        reason: str,
        action_taken: str = "NONE",
        stderr_lines: Optional[List[str]] = None,
        details: Optional[Dict[str, str]] = None,
        recipient_email: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Send an alert email for FAILED runs, Zombie interventions, GPU overheating, or low disk."""
        if await self.has_sent_notification_type(db, session_id, notification_type):
            return {
                "status": "SKIPPED",
                "session_id": str(session_id),
                "message": f"{notification_type} alert already sent for this session.",
            }

        target_email = recipient_email or await self.get_owner_email(db, project_id=project_id)
        subject = f"TrainPilot Alert - {alert_title}"

        log_entry = EmailNotificationLog(
            session_id=session_id,
            project_id=project_id,
            recipient_email=target_email or "",
            subject=subject,
            notification_type=notification_type,
            system_action=action_taken,
            status="PENDING",
        )
        db.add(log_entry)
        await db.commit()
        await db.refresh(log_entry)

        if not is_valid_email(target_email):
            err = f"Invalid or missing recipient email address: '{target_email or ''}'."
            log_entry.status = "FAILED"
            log_entry.error_message = err
            await db.commit()
            return {"status": "FAILED", "log_id": str(log_entry.id), "error": err}

        if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
            err = "SMTP credentials (SMTP_USER / SMTP_PASSWORD) are not configured."
            log_entry.status = "FAILED"
            log_entry.error_message = err
            await db.commit()
            return {"status": "FAILED", "log_id": str(log_entry.id), "error": err}

        details_rows = ""
        for k, v in (details or {}).items():
            details_rows += (
                f'<tr><td style="padding:10px 14px;border-bottom:1px solid #1e293b;font-size:13px;color:#94a3b8;width:40%;">'
                f'{html.escape(str(k))}</td>'
                f'<td style="padding:10px 14px;border-bottom:1px solid #1e293b;font-size:13px;color:#e2e8f0;font-family:monospace;">'
                f'{html.escape(str(v))}</td></tr>'
            )

        stderr_block = ""
        stderr_text = ""
        if stderr_lines:
            tail = stderr_lines[-20:]
            stderr_text = "\n\nLast 20 stderr lines:\n" + "\n".join(tail)
            escaped_stderr = html.escape("\n".join(tail))
            stderr_block = (
                f'<div style="margin-top:18px;">'
                f'<div style="font-size:12px;font-weight:700;color:#fca5a5;margin-bottom:8px;">Last 20 lines of stderr</div>'
                f'<pre style="margin:0;padding:12px;background-color:#020617;border:1px solid #334155;border-radius:10px;'
                f'font-size:11px;line-height:1.5;color:#f87171;white-space:pre-wrap;word-break:break-word;">{escaped_stderr}</pre>'
                f'</div>'
            )

        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        html_body = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8" /><title>{html.escape(subject)}</title></head>
<body style="margin:0;padding:32px 16px;background-color:#0f172a;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#e2e8f0;">
  <table role="presentation" width="620" align="center" cellspacing="0" cellpadding="0" style="max-width:620px;width:100%;background-color:#1e293b;border:1px solid #334155;border-radius:16px;overflow:hidden;">
    <tr>
      <td style="background:linear-gradient(135deg,#991b1b,#0f172a);padding:24px 28px;border-bottom:1px solid #334155;">
        <div style="font-size:11px;font-weight:700;letter-spacing:1.5px;text-transform:uppercase;color:#fca5a5;">TrainPilot Guard &amp; Alert</div>
        <h2 style="margin:8px 0 0 0;font-size:20px;color:#ffffff;">{html.escape(alert_title)}</h2>
        <p style="margin:6px 0 0 0;font-size:12px;color:#cbd5e1;">Session ID: <span style="font-family:monospace;">{html.escape(str(session_id))}</span></p>
      </td>
    </tr>
    <tr>
      <td style="padding:24px 28px;">
        <p style="margin:0 0 16px 0;font-size:14px;line-height:1.6;color:#f1f5f9;">{html.escape(reason)}</p>
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#0f172a;border:1px solid #334155;border-radius:12px;">
          <tr><td style="padding:10px 14px;border-bottom:1px solid #1e293b;font-size:13px;color:#94a3b8;width:40%;">Project</td><td style="padding:10px 14px;border-bottom:1px solid #1e293b;font-size:13px;font-weight:600;color:#ffffff;">{html.escape(project_name)}</td></tr>
          <tr><td style="padding:10px 14px;border-bottom:1px solid #1e293b;font-size:13px;color:#94a3b8;">Model</td><td style="padding:10px 14px;border-bottom:1px solid #1e293b;font-size:13px;font-weight:600;color:#ffffff;">{html.escape(model_name)}</td></tr>
          <tr><td style="padding:10px 14px;border-bottom:1px solid #1e293b;font-size:13px;color:#94a3b8;">Action Taken</td><td style="padding:10px 14px;border-bottom:1px solid #1e293b;font-size:13px;font-weight:700;color:#fbbf24;">{html.escape(action_taken)}</td></tr>
          <tr><td style="padding:10px 14px;border-bottom:1px solid #1e293b;font-size:13px;color:#94a3b8;">Timestamp</td><td style="padding:10px 14px;border-bottom:1px solid #1e293b;font-size:13px;color:#e2e8f0;">{html.escape(now_str)}</td></tr>
          {details_rows}
        </table>
        {stderr_block}
      </td>
    </tr>
  </table>
</body>
</html>"""

        text_body = (
            f"{subject}\n\n"
            f"Project: {project_name}\n"
            f"Model: {model_name}\n"
            f"Reason: {reason}\n"
            f"Action Taken: {action_taken}\n"
            f"Timestamp: {now_str}\n"
            f"{stderr_text}\n"
        )

        try:
            await self._send_smtp_message(target_email, subject, text_body, html_body)
            log_entry.status = "SENT"
            log_entry.sent_at = datetime.now(timezone.utc)
            db.add(
                Notification(
                    session_id=session_id,
                    title=subject,
                    message=reason,
                    channel="EMAIL",
                    status="SENT",
                )
            )
            await db.commit()
            return {
                "status": "SENT",
                "log_id": str(log_entry.id),
                "recipient_email": target_email,
                "notification_type": notification_type,
            }
        except aiosmtplib.SMTPAuthenticationError as e:
            err = f"SMTP authentication failed: {e}"
        except asyncio.TimeoutError:
            err = f"SMTP connection timed out after {settings.SMTP_TIMEOUT_SEC}s."
        except aiosmtplib.SMTPException as e:
            err = f"SMTP error: {e}"
        except Exception as e:
            err = f"Unexpected error sending alert email: {e}"

        logger.error(f"Failed to send {notification_type} email for session {session_id}: {err}")
        log_entry.status = "FAILED"
        log_entry.error_message = err
        await db.commit()
        return {"status": "FAILED", "log_id": str(log_entry.id), "recipient_email": target_email, "error": err}

    async def get_recent_logs(
        self, db: AsyncSession, limit: int = 20, session_id: Optional[UUID] = None
    ) -> List[Dict[str, Any]]:
        query = select(EmailNotificationLog).order_by(desc(EmailNotificationLog.created_at)).limit(limit)
        if session_id:
            query = query.where(EmailNotificationLog.session_id == session_id)
        result = await db.execute(query)
        rows = result.scalars().all()
        return [
            {
                "id": str(row.id),
                "session_id": str(row.session_id) if row.session_id else None,
                "project_id": str(row.project_id) if row.project_id else None,
                "recipient_email": row.recipient_email,
                "subject": row.subject,
                "notification_type": row.notification_type,
                "system_action": row.system_action,
                "shutdown_delay_sec": row.shutdown_delay_sec,
                "status": row.status,
                "error_message": row.error_message,
                "sent_at": row.sent_at.isoformat() if row.sent_at else None,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]


email_service = EmailNotificationService()

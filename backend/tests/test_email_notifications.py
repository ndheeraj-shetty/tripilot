import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import aiosmtplib
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Ensure backend package is importable
BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.core.config import settings
from app.core.database import Base
from app.domain.models.models import Configuration, EmailNotificationLog, Project, TrainingSession
from app.services.email_service import SUBJECT_TRAINING_COMPLETED, EmailNotificationService
from app.services.training_manager import ActiveTrainingSession, TrainingManager


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    await engine.dispose()


async def _seed_project_and_session(db: AsyncSession, automation_enabled: bool = True, status: str = "COMPLETED"):
    project = Project(
        id=uuid.uuid4(),
        name="ResNet50-Classifier",
        description="Test project",
        framework="PyTorch",
        model_name="resnet50",
        dataset_path="./data",
        training_script_path="./train.py",
        output_dir="./storage/outputs",
        checkpoint_dir="./storage/checkpoints",
        automation_enabled=automation_enabled,
    )
    db.add(project)
    now = datetime.now(timezone.utc)
    session_obj = TrainingSession(
        id=uuid.uuid4(),
        project_id=project.id,
        session_name="Run-001",
        status=status,
        start_time=now - timedelta(minutes=5, seconds=12),
        end_time=now,
        exit_code=0 if status == "COMPLETED" else 1,
    )
    db.add(session_obj)
    await db.commit()
    return project, session_obj


@pytest.mark.asyncio
async def test_1_and_8_and_9_successful_training_sends_email_before_shutdown(db_session: AsyncSession, monkeypatch):
    project, sess = await _seed_project_and_session(db_session, automation_enabled=True, status="COMPLETED")
    db_session.add_all([
        Configuration(key="email_notifications_enabled", value=True),
        Configuration(key="owner_email", value="owner@example.com"),
        Configuration(key="auto_shutdown_enabled", value=True),
        Configuration(key="auto_shutdown_action", value="SHUTDOWN"),
        Configuration(key="auto_shutdown_delay_sec", value=45),
    ])
    await db_session.commit()

    monkeypatch.setattr(settings, "SMTP_USER", "bot@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-password-16ch")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "bot@gmail.com")

    call_order = []

    async def fake_smtp_send(*args, **kwargs):
        call_order.append("EMAIL_SENT")

    async def fake_execute_action(action_type, params, ctx):
        call_order.append(f"ACTION:{action_type}:{params.get('grace_period_sec', '')}")
        res = MagicMock()
        res.success = True
        res.details = {"saved_path": "./storage/outputs/best_models/best_model_test.pt"} if action_type == "SAVE_BEST_MODEL" else {}
        return res

    session_factory = async_sessionmaker(bind=db_session.bind, class_=AsyncSession, expire_on_commit=False)

    tm = TrainingManager()
    with (
        patch("app.services.training_manager.AsyncSessionLocal", session_factory),
        patch("app.services.email_service.aiosmtplib.send", side_effect=fake_smtp_send),
        patch("app.services.training_manager.action_executor.execute_action", side_effect=fake_execute_action),
        patch("app.services.training_manager.ws_manager.broadcast_to_session", new_callable=AsyncMock),
    ):
        await tm._handle_training_completion(str(sess.id), sess.id, str(project.id))

    assert call_order[0] == "ACTION:SAVE_BEST_MODEL:"
    assert call_order[1] == "ACTION:GENERATE_REPORT:"
    assert call_order[2] == "EMAIL_SENT"
    assert call_order[3] == "ACTION:SYSTEM_SHUTDOWN:45"

    # Verify email log persisted
    logs = await EmailNotificationService().get_recent_logs(db_session, session_id=sess.id)
    assert len(logs) == 1
    assert logs[0]["status"] == "SENT"
    assert logs[0]["recipient_email"] == "owner@example.com"
    assert logs[0]["system_action"] == "SHUTDOWN"


@pytest.mark.asyncio
async def test_2_failed_training_does_not_send_success_email_or_shutdown():
    tm = TrainingManager()
    mock_pm = MagicMock()
    mock_pm.process = MagicMock()
    mock_pm.process.poll.return_value = 1  # Non-zero exit code -> FAILED

    sid = str(uuid.uuid4())
    pid = str(uuid.uuid4())
    active_run = ActiveTrainingSession(session_id=sid, project_id=pid, pm=mock_pm, adapter=MagicMock())
    tm.active_sessions[sid] = active_run

    with (
        patch.object(tm.collector, "collect", return_value={
            "cpu_utilization_pct": 10.0, "ram_used_bytes": 1000, "ram_total_bytes": 2000, "disk_free_space_bytes": 5000
        }),
        patch("app.services.training_manager.AsyncSessionLocal") as mock_db_cls,
        patch("app.services.training_manager.ws_manager.broadcast_to_session", new_callable=AsyncMock),
        patch.object(tm, "_handle_training_completion", new_callable=AsyncMock) as mock_complete,
    ):
        mock_db = AsyncMock()
        mock_db_cls.return_value.__aenter__.return_value = mock_db
        with patch("app.services.training_manager.SessionRepository") as mock_repo_cls:
            mock_repo_cls.return_value.add_telemetry = AsyncMock()
            mock_repo_cls.return_value.update_status = AsyncMock()
            await tm._poll_telemetry(sid, uuid.UUID(sid), 12345)

    assert active_run.status == "FAILED"
    mock_complete.assert_not_called()


@pytest.mark.asyncio
async def test_3_cancelled_training_does_not_send_success_email_or_shutdown():
    tm = TrainingManager()
    mock_pm = MagicMock()
    mock_pm.stop_process = AsyncMock(return_value=-1)

    sid = str(uuid.uuid4())
    pid = str(uuid.uuid4())
    active_run = ActiveTrainingSession(session_id=sid, project_id=pid, pm=mock_pm, adapter=MagicMock())
    tm.active_sessions[sid] = active_run

    with (
        patch("app.services.training_manager.AsyncSessionLocal") as mock_db_cls,
        patch("app.services.training_manager.ws_manager.broadcast_to_session", new_callable=AsyncMock),
        patch.object(tm, "_handle_training_completion", new_callable=AsyncMock) as mock_complete,
    ):
        mock_db = AsyncMock()
        mock_db_cls.return_value.__aenter__.return_value = mock_db
        with patch("app.services.training_manager.SessionRepository") as mock_repo_cls:
            mock_repo_cls.return_value.update_status = AsyncMock()
            exit_code = await tm.stop_training(sid)

    assert exit_code == -1
    assert active_run.status == "CANCELLED"
    mock_complete.assert_not_called()


@pytest.mark.asyncio
async def test_4_smtp_authentication_failure_logs_error_and_persists_failed(db_session: AsyncSession, monkeypatch):
    project, sess = await _seed_project_and_session(db_session)
    monkeypatch.setattr(settings, "SMTP_USER", "bot@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "wrong-password")

    svc = EmailNotificationService()
    with patch(
        "app.services.email_service.aiosmtplib.send",
        side_effect=aiosmtplib.SMTPAuthenticationError(535, "5.7.8 Username and Password not accepted"),
    ):
        res = await svc.send_training_completed_email(
            db_session,
            session_id=sess.id,
            project_id=project.id,
            project_name=project.name,
            model_name=project.model_name,
            completion_status="COMPLETED",
            duration_str="5m 12s",
            checkpoint_info="best.pt",
            completed_at_str="2026-12-22 15:30:00 UTC",
            system_action="SHUTDOWN",
            shutdown_delay_sec=30,
            recipient_email="owner@example.com",
        )

    assert res["status"] == "FAILED"
    assert "authentication failed" in res["error"].lower()
    logs = await svc.get_recent_logs(db_session, session_id=sess.id)
    assert logs[0]["status"] == "FAILED"


@pytest.mark.asyncio
async def test_5_invalid_recipient_email_rejected(db_session: AsyncSession, monkeypatch):
    project, sess = await _seed_project_and_session(db_session)
    monkeypatch.setattr(settings, "SMTP_USER", "bot@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-password")

    svc = EmailNotificationService()
    with patch("app.services.email_service.aiosmtplib.send", new_callable=AsyncMock) as mock_send:
        res = await svc.send_training_completed_email(
            db_session,
            session_id=sess.id,
            project_id=project.id,
            project_name=project.name,
            model_name=project.model_name,
            completion_status="COMPLETED",
            duration_str="5m 12s",
            checkpoint_info="best.pt",
            completed_at_str="2026-12-22 15:30:00 UTC",
            system_action="SHUTDOWN",
            shutdown_delay_sec=30,
            recipient_email="not-an-email",
        )

    mock_send.assert_not_called()
    assert res["status"] == "FAILED"
    assert "invalid" in res["error"].lower()


@pytest.mark.asyncio
async def test_6_duplicate_completion_events_prevented(db_session: AsyncSession, monkeypatch):
    project, sess = await _seed_project_and_session(db_session)
    monkeypatch.setattr(settings, "SMTP_USER", "bot@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-password")

    svc = EmailNotificationService()
    with patch("app.services.email_service.aiosmtplib.send", new_callable=AsyncMock) as mock_send:
        first = await svc.send_training_completed_email(
            db_session,
            session_id=sess.id,
            project_id=project.id,
            project_name=project.name,
            model_name=project.model_name,
            completion_status="COMPLETED",
            duration_str="5m 12s",
            checkpoint_info="best.pt",
            completed_at_str="2026-12-22 15:30:00 UTC",
            system_action="SHUTDOWN",
            shutdown_delay_sec=30,
            recipient_email="owner@example.com",
        )
        second = await svc.send_training_completed_email(
            db_session,
            session_id=sess.id,
            project_id=project.id,
            project_name=project.name,
            model_name=project.model_name,
            completion_status="COMPLETED",
            duration_str="5m 12s",
            checkpoint_info="best.pt",
            completed_at_str="2026-12-22 15:30:00 UTC",
            system_action="SHUTDOWN",
            shutdown_delay_sec=30,
            recipient_email="owner@example.com",
        )

    assert first["status"] == "SENT"
    assert second["status"] == "SKIPPED"
    assert mock_send.call_count == 1


@pytest.mark.asyncio
async def test_7_shutdown_disabled_sends_email_without_shutdown(db_session: AsyncSession, monkeypatch):
    project, sess = await _seed_project_and_session(db_session, automation_enabled=True, status="COMPLETED")
    db_session.add_all([
        Configuration(key="email_notifications_enabled", value=True),
        Configuration(key="owner_email", value="owner@example.com"),
        Configuration(key="auto_shutdown_enabled", value=False),
        Configuration(key="auto_shutdown_action", value="SHUTDOWN"),
        Configuration(key="auto_shutdown_delay_sec", value=30),
    ])
    await db_session.commit()

    monkeypatch.setattr(settings, "SMTP_USER", "bot@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-password")

    executed_actions = []

    async def fake_execute_action(action_type, params, ctx):
        executed_actions.append(action_type)
        res = MagicMock()
        res.success = True
        res.details = {}
        return res

    session_factory = async_sessionmaker(bind=db_session.bind, class_=AsyncSession, expire_on_commit=False)

    tm = TrainingManager()
    with (
        patch("app.services.training_manager.AsyncSessionLocal", session_factory),
        patch("app.services.email_service.aiosmtplib.send", new_callable=AsyncMock) as mock_send,
        patch("app.services.training_manager.action_executor.execute_action", side_effect=fake_execute_action),
        patch("app.services.training_manager.ws_manager.broadcast_to_session", new_callable=AsyncMock),
    ):
        await tm._handle_training_completion(str(sess.id), sess.id, str(project.id))

    assert mock_send.call_count == 1
    assert "SAVE_BEST_MODEL" in executed_actions
    assert "GENERATE_REPORT" in executed_actions
    assert not any(a.startswith("SYSTEM_") for a in executed_actions)

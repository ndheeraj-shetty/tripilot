import asyncio
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.api.v1.endpoints.training import list_training_sessions
from app.core.config import settings
from app.core.database import Base
from app.domain.models.models import Configuration, Project, SystemTelemetry, TrainingSession
from app.services.email_service import EmailNotificationService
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


async def _seed_project_and_session(db: AsyncSession):
    project = Project(
        id=uuid.uuid4(),
        name="Zombie-Guard-Test",
        framework="PyTorch",
        model_name="ResNet18",
        dataset_path="./data",
        training_script_path="./train.py",
        output_dir="./storage/outputs",
        checkpoint_dir="./storage/checkpoints",
    )
    db.add(project)
    now = datetime.now(timezone.utc)
    sess = TrainingSession(
        id=uuid.uuid4(),
        project_id=project.id,
        session_name="Run-Zombie-01",
        status="RUNNING",
        start_time=now - timedelta(hours=1),
        end_time=now,
    )
    db.add(sess)
    db.add_all([
        Configuration(key="email_notifications_enabled", value=True),
        Configuration(key="failure_anomaly_email_enabled", value=True),
        Configuration(key="owner_email", value="owner@example.com"),
        Configuration(key="zombie_guard_enabled", value=True),
        Configuration(key="zombie_action", value="TERMINATE"),
        Configuration(key="nan_loss_auto_stop", value=True),
        Configuration(key="gpu_idle_timeout_min", value=5),
        Configuration(key="early_stopping_patience", value=2),
        Configuration(key="gpu_overheat_threshold_c", value=85.0),
        Configuration(key="low_disk_threshold_gb", value=5.0),
        Configuration(key="electricity_rate_per_kwh", value=0.20),
        Configuration(key="cloud_gpu_rate_per_hr", value=3.00),
    ])
    await db.commit()
    return project, sess


@pytest.mark.asyncio
async def test_nan_loss_auto_stops_and_sends_email(db_session: AsyncSession, monkeypatch):
    project, sess = await _seed_project_and_session(db_session)
    monkeypatch.setattr(settings, "SMTP_USER", "bot@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-pass")

    session_factory = async_sessionmaker(bind=db_session.bind, class_=AsyncSession, expire_on_commit=False)
    tm = TrainingManager()
    mock_pm = MagicMock()
    mock_pm.stop_process = AsyncMock(return_value=-1)
    active_run = ActiveTrainingSession(str(sess.id), str(project.id), mock_pm, MagicMock())

    with (
        patch("app.services.training_manager.AsyncSessionLocal", session_factory),
        patch("app.services.training_manager.ws_manager.broadcast_to_session", new_callable=AsyncMock),
        patch("app.services.email_service.aiosmtplib.send", new_callable=AsyncMock) as mock_send,
    ):
        await tm._check_nan_loss_zombie(str(sess.id), sess.id, str(project.id), active_run, "Epoch 2 | Loss: nan")

    assert active_run.zombie_triggered is True
    assert active_run.status == "CANCELLED"
    mock_pm.stop_process.assert_awaited_once()
    mock_send.assert_awaited_once()
    logs = await EmailNotificationService().get_recent_logs(db_session, session_id=sess.id)
    assert logs[0]["notification_type"] == "ZOMBIE_STOPPED"
    assert logs[0]["status"] == "SENT"


@pytest.mark.asyncio
async def test_early_stopping_divergence_triggers_zombie_guard(db_session: AsyncSession, monkeypatch):
    project, sess = await _seed_project_and_session(db_session)
    monkeypatch.setattr(settings, "SMTP_USER", "bot@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-pass")

    session_factory = async_sessionmaker(bind=db_session.bind, class_=AsyncSession, expire_on_commit=False)
    tm = TrainingManager()
    mock_pm = MagicMock()
    mock_pm.stop_process = AsyncMock(return_value=-1)
    active_run = ActiveTrainingSession(str(sess.id), str(project.id), mock_pm, MagicMock())
    active_run.val_loss_increase_streak = 2

    with (
        patch("app.services.training_manager.AsyncSessionLocal", session_factory),
        patch("app.services.training_manager.ws_manager.broadcast_to_session", new_callable=AsyncMock),
        patch("app.services.email_service.aiosmtplib.send", new_callable=AsyncMock) as mock_send,
    ):
        await tm._check_early_stopping_zombie(str(sess.id), sess.id, str(project.id), active_run)

    assert active_run.zombie_triggered is True
    mock_pm.stop_process.assert_awaited_once()
    mock_send.assert_awaited_once()


@pytest.mark.asyncio
async def test_gpu_idle_overheat_and_low_disk_guards(db_session: AsyncSession, monkeypatch):
    project, sess = await _seed_project_and_session(db_session)
    monkeypatch.setattr(settings, "SMTP_USER", "bot@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-pass")

    session_factory = async_sessionmaker(bind=db_session.bind, class_=AsyncSession, expire_on_commit=False)
    tm = TrainingManager()
    mock_pm = MagicMock()
    mock_pm.stop_process = AsyncMock(return_value=-1)
    active_run = ActiveTrainingSession(str(sess.id), str(project.id), mock_pm, MagicMock())
    active_run.gpu_idle_since = time.time() - 360  # 6 mins > 5 mins timeout

    telem = {
        "gpu_memory_total_mb": 8192.0,
        "gpu_utilization_pct": 0.5,
        "gpu_temperature_c": 91.0,
        "disk_free_space_bytes": int(2.0 * (1024 ** 3)),
    }

    with (
        patch("app.services.training_manager.AsyncSessionLocal", session_factory),
        patch("app.services.training_manager.ws_manager.broadcast_to_session", new_callable=AsyncMock),
        patch("app.services.email_service.aiosmtplib.send", new_callable=AsyncMock) as mock_send,
    ):
        await tm._evaluate_hardware_guards(str(sess.id), sess.id, active_run, telem)

    assert active_run.overheat_alert_sent is True
    assert active_run.low_disk_alert_sent is True
    assert active_run.zombie_triggered is True
    assert mock_send.await_count == 3


@pytest.mark.asyncio
async def test_failed_run_sends_email_with_last_20_stderr_lines(db_session: AsyncSession, monkeypatch):
    project, sess = await _seed_project_and_session(db_session)
    monkeypatch.setattr(settings, "SMTP_USER", "bot@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-pass")

    session_factory = async_sessionmaker(bind=db_session.bind, class_=AsyncSession, expire_on_commit=False)
    tm = TrainingManager()
    stderr_lines = [f"Traceback line {i}" for i in range(1, 26)]
    sent_messages = []

    async def capture_send(msg, *args, **kwargs):
        sent_messages.append(msg.get_body(preferencelist=("plain",)).get_content())

    with (
        patch("app.services.training_manager.AsyncSessionLocal", session_factory),
        patch("app.services.email_service.aiosmtplib.send", side_effect=capture_send),
    ):
        await tm._handle_training_failure(str(sess.id), sess.id, str(project.id), 1, stderr_lines[-20:])

    assert len(sent_messages) == 1
    assert "Traceback line 25" in sent_messages[0]
    assert "Traceback line 6" in sent_messages[0]
    assert "Traceback line 1\n" not in sent_messages[0]


@pytest.mark.asyncio
async def test_real_electricity_and_cloud_cost_calculation(db_session: AsyncSession):
    project, sess = await _seed_project_and_session(db_session)
    sess.status = "COMPLETED"
    db_session.add(
        SystemTelemetry(
            session_id=sess.id,
            cpu_utilization_pct=40.0,
            ram_used_bytes=4_000_000_000,
            ram_total_bytes=16_000_000_000,
            gpu_power_draw_watts=250.0,
            disk_free_space_bytes=100_000_000_000,
        )
    )
    await db_session.commit()

    res = await list_training_sessions(project_id=project.id, limit=10, db=db_session)
    item = res["sessions"][0]
    # 250W for 1h = 0.25 kWh; elec_cost = 0.25 * $0.20 = $0.05; cloud_cost = 1h * $3.00 = $3.00; saved = $2.95
    assert abs(item["energy_kwh"] - 0.25) < 1e-4
    assert abs(item["electricity_cost"] - 0.05) < 1e-4
    assert abs(item["cloud_cost"] - 3.00) < 1e-4
    assert abs(item["money_saved"] - 2.95) < 1e-4


@pytest.mark.asyncio
async def test_kill_process_sends_stopped_email(db_session: AsyncSession, monkeypatch):
    project, sess = await _seed_project_and_session(db_session)
    monkeypatch.setattr(settings, "SMTP_USER", "bot@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-pass")

    session_factory = async_sessionmaker(bind=db_session.bind, class_=AsyncSession, expire_on_commit=False)
    tm = TrainingManager()
    mock_pm = MagicMock()
    mock_pm.stop_process = AsyncMock(return_value=-1)
    active_run = ActiveTrainingSession(str(sess.id), str(project.id), mock_pm, MagicMock())
    tm.active_sessions[str(sess.id)] = active_run

    with (
        patch("app.services.training_manager.AsyncSessionLocal", session_factory),
        patch("app.services.training_manager.ws_manager.broadcast_to_session", new_callable=AsyncMock),
        patch("app.services.email_service.aiosmtplib.send", new_callable=AsyncMock) as mock_send,
    ):
        ok = await tm.kill_process(str(sess.id))
        await asyncio.sleep(0.05)

    assert ok is True
    mock_send.assert_awaited_once()
    logs = await EmailNotificationService().get_recent_logs(db_session, session_id=sess.id)
    assert logs[0]["notification_type"] == "TRAINING_STOPPED"
    assert logs[0]["system_action"] == "KILLED"


def test_pytorch_adapter_epoch_and_batch_tracking():
    from app.adapters.pytorch_adapter import PyTorchAdapter
    adapter = PyTorchAdapter()
    p1 = adapter.parse_stdout_line("Epoch [2/5] | Batch [14/50] | Loss: 0.412")
    assert p1 is not None
    assert p1.epoch == 2
    assert p1.total_epochs == 5
    assert p1.current_batch == 14
    assert p1.total_batches == 50

    p2 = adapter.parse_stdout_line('{"epoch": 3, "total_epochs": 5, "batch": 25, "total_batches": 50, "loss": 0.31}')
    assert p2 is not None
    assert p2.epoch == 3
    assert p2.total_epochs == 5
    assert p2.current_batch == 25
    assert p2.total_batches == 50

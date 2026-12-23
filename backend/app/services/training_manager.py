import asyncio
import os
import re
import sys
import logging
import time
from typing import Dict, Any, Optional, List
from uuid import UUID

from datetime import datetime, timezone
from sqlalchemy import desc, select
from app.core.database import AsyncSessionLocal
from app.repositories.project_repo import ProjectRepository
from app.repositories.session_repo import SessionRepository
from app.domain.models.models import Checkpoint
from app.services.settings_service import SettingsService
from app.services.email_service import email_service, format_duration
from app.automation.notification_manager import notification_manager
from app.launcher.process_manager import WindowsProcessManager
from app.monitoring.system_collector import SystemCollector
from app.websockets.ws_manager import ws_manager
from app.adapters.pytorch_adapter import PyTorchAdapter
from app.adapters.tensorflow_adapter import TensorFlowAdapter
from app.adapters.yolo_adapter import YOLOAdapter
from app.domain.schemas.telemetry_schema import MetricData, TelemetryData
from app.automation.action_executor import action_executor, ExecutionContext

logger = logging.getLogger(__name__)

NAN_LOSS_PATTERN = re.compile(
    r'(?:train[\s_]*loss|training[\s_]*loss|val[\s_]*loss|validation[\s_]*loss|\bloss)[:=\s]+(?:nan|inf|-inf)\b',
    re.IGNORECASE,
)


class ActiveTrainingSession:
    def __init__(self, session_id: str, project_id: str, pm: WindowsProcessManager, adapter: Any):
        self.session_id = session_id
        self.project_id = project_id
        self.pm = pm
        self.adapter = adapter
        self.status = "RUNNING"
        self.gpu_state = "Active"
        self.pid: Optional[int] = None
        self.telemetry_task: Optional[asyncio.Task] = None
        self.metrics_history: List[Dict[str, Any]] = []
        self.logs_history: List[str] = []
        self.stderr_history: List[str] = []
        self.gpu_idle_since: Optional[float] = None
        self.last_val_loss: Optional[float] = None
        self.val_loss_increase_streak: int = 0
        self.last_val_epoch: int = -1
        self.zombie_triggered: bool = False
        self.overheat_alert_sent: bool = False
        self.low_disk_alert_sent: bool = False

class TrainingManager:
    def __init__(self):
        self.active_sessions: Dict[str, ActiveTrainingSession] = {}
        self.collector = SystemCollector()

    def get_adapter_for_framework(self, framework: str):
        fw = framework.lower()
        if "pytorch" in fw or "torch" in fw:
            return PyTorchAdapter()
        elif "tensorflow" in fw or "tf" in fw:
            return TensorFlowAdapter()
        elif "yolo" in fw or "ultralytics" in fw:
            return YOLOAdapter()
        else:
            return PyTorchAdapter()

    async def start_training(self, project_id: UUID, session_name: Optional[str] = None, hyperparameters: Optional[Dict[str, Any]] = None, extra_args: Optional[List[str]] = None) -> Dict[str, Any]:
        async with AsyncSessionLocal() as db:
            proj_repo = ProjectRepository(db)
            session_repo = SessionRepository(db)

            logger.info(f"[STEP 2/6] Loading project from database for ID: {project_id}")
            project = await proj_repo.get_by_id(project_id)
            if not project:
                raise ValueError(f"Project with ID '{project_id}' not found.")

            adapter = self.get_adapter_for_framework(project.framework)

            # Resolve script path
            script_path = project.training_script_path
            if script_path and not os.path.isabs(script_path):
                root_candidate = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", script_path))
                if os.path.exists(root_candidate):
                    script_path = root_candidate

            # Validate environment & training script
            logger.info(f"[STEP 3/6] Validating environment and project paths: script_path='{script_path}'")
            val_res = adapter.validate_environment(script_path)
            if not val_res.is_valid:
                raise ValueError(f"Environment validation failed: {'; '.join(val_res.errors)}")

            # Ensure output and checkpoint directories exist
            output_dir = project.output_dir or "./storage/outputs"
            checkpoint_dir = project.checkpoint_dir or "./storage/checkpoints"
            if not os.path.isabs(output_dir):
                output_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", output_dir))
            if not os.path.isabs(checkpoint_dir):
                checkpoint_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", checkpoint_dir))

            os.makedirs(output_dir, exist_ok=True)
            os.makedirs(checkpoint_dir, exist_ok=True)
            logger.info(f"Verified working directories. Output: '{output_dir}', Checkpoint: '{checkpoint_dir}'")

            # Create session record in DB
            s_name = session_name or f"Run-{project.name}-{project_id.hex[:6]}"
            session_obj = await session_repo.create_session(
                project_id=project_id,
                session_name=s_name,
                hyperparameters=hyperparameters or {}
            )
            session_id_str = str(session_obj.id)
            await session_repo.update_status(session_obj.id, "STARTING")
            await ws_manager.broadcast_to_session(session_id_str, {
                "type": "STATUS_UPDATE",
                "session_id": session_id_str,
                "status": "STARTING"
            })

            # Build launch command
            cmd = adapter.build_launch_command(
                script_path=script_path,
                hyperparameters=hyperparameters or {},
                extra_args=extra_args
            )

            pm = WindowsProcessManager(session_id=session_id_str)
            active_run = ActiveTrainingSession(
                session_id=session_id_str,
                project_id=str(project_id),
                pm=pm,
                adapter=adapter
            )
            self.active_sessions[session_id_str] = active_run

            # Callbacks for stdout & stderr streams
            async def on_stdout(line: str):
                logger.info(f"[{session_id_str[:8]}] stdout: {line}")
                active_run.logs_history.append(line)
                
                # Push console log line to WebSocket clients
                await ws_manager.broadcast_to_session(session_id_str, {
                    "type": "CONSOLE_LOG",
                    "session_id": session_id_str,
                    "stream": "stdout",
                    "line": line
                })

                # Store log in database
                try:
                    async with AsyncSessionLocal() as log_db:
                        l_repo = SessionRepository(log_db)
                        await l_repo.add_log_line(session_obj.id, "stdout", line)
                except Exception as e:
                    logger.error(f"Error persisting stdout log to DB: {e}")

                # Parse metrics
                parsed = adapter.parse_stdout_line(line)
                if parsed:
                    metric_payload = parsed.model_dump()
                    metric_payload["training_run_id"] = session_id_str
                    metric_payload["project_id"] = str(project_id)
                    metric_payload["timestamp"] = datetime.now(timezone.utc).isoformat()
                    if metric_payload.get("current_batch") is None:
                        metric_payload["current_batch"] = metric_payload.get("step", 0)

                    # Store batch/epoch totals inside extra_metrics for DB reload restoration
                    extra_dict = dict(parsed.extra_metrics or {})
                    if parsed.total_epochs is not None:
                        extra_dict["total_epochs"] = parsed.total_epochs
                    if parsed.current_batch is not None:
                        extra_dict["current_batch"] = parsed.current_batch
                    if parsed.total_batches is not None:
                        extra_dict["total_batches"] = parsed.total_batches
                    if parsed.progress_pct is not None:
                        extra_dict["progress_pct"] = parsed.progress_pct

                    active_run.metrics_history.append(metric_payload)
                    try:
                        async with AsyncSessionLocal() as metric_db:
                            m_repo = SessionRepository(metric_db)
                            m_data = MetricData(**parsed.model_dump())
                            m_data.extra_metrics = extra_dict
                            await m_repo.add_metric(session_obj.id, m_data)
                    except Exception as e:
                        logger.error(f"Error persisting metric to DB: {e}")

                    # Push metric update to WebSocket
                    await ws_manager.broadcast_to_session(session_id_str, {
                        "type": "METRIC_UPDATE",
                        "session_id": session_id_str,
                        "project_id": str(project_id),
                        "metric": metric_payload
                    })

                    # Check for Validation Loss divergence (Early Stopping Zombie Guard)
                    if parsed.val_loss is not None and parsed.epoch != active_run.last_val_epoch:
                        active_run.last_val_epoch = parsed.epoch
                        if active_run.last_val_loss is not None and parsed.val_loss > active_run.last_val_loss:
                            active_run.val_loss_increase_streak += 1
                        else:
                            active_run.val_loss_increase_streak = 0
                        active_run.last_val_loss = parsed.val_loss

                        asyncio.create_task(
                            self._check_early_stopping_zombie(session_id_str, session_obj.id, str(project_id), active_run)
                        )

                # Check for NaN / Inf loss in stdout
                if NAN_LOSS_PATTERN.search(line) and not active_run.zombie_triggered:
                    asyncio.create_task(
                        self._check_nan_loss_zombie(session_id_str, session_obj.id, str(project_id), active_run, line)
                    )

            async def on_stderr(line: str):
                logger.warning(f"[{session_id_str[:8]}] stderr: {line}")
                active_run.logs_history.append(line)
                active_run.stderr_history.append(line)
                if len(active_run.stderr_history) > 50:
                    active_run.stderr_history = active_run.stderr_history[-50:]
                await ws_manager.broadcast_to_session(session_id_str, {
                    "type": "CONSOLE_LOG",
                    "session_id": session_id_str,
                    "stream": "stderr",
                    "line": line
                })
                try:
                    async with AsyncSessionLocal() as log_db:
                        l_repo = SessionRepository(log_db)
                        await l_repo.add_log_line(session_obj.id, "stderr", line)
                except Exception as e:
                    logger.error(f"Error persisting stderr log to DB: {e}")

            # Start process
            logger.info(f"[STEP 4/6] Spawning training subprocess: {' '.join(cmd)}")
            pid = await pm.start_process(
                command=cmd,
                cwd=output_dir,
                stdout_callback=on_stdout,
                stderr_callback=on_stderr
            )
            active_run.pid = pid
            logger.info(f"[STEP 5/6] Process spawned with PID: {pid}. Streaming logs & telemetry...")

            await session_repo.update_status(session_obj.id, "RUNNING", pid=pid)
            await ws_manager.broadcast_to_session(session_id_str, {
                "type": "STATUS_UPDATE",
                "session_id": session_id_str,
                "status": "RUNNING",
                "pid": pid
            })

            # Start 1Hz hardware telemetry background task
            active_run.telemetry_task = asyncio.create_task(self._poll_telemetry(session_id_str, session_obj.id, pid))

            return {
                "session_id": session_id_str,
                "project_id": str(project_id),
                "session_name": s_name,
                "status": "RUNNING",
                "pid": pid
            }

    async def _poll_telemetry(self, session_id_str: str, session_uuid: UUID, pid: int):
        """1Hz background task recording hardware metrics and broadcasting via WS."""
        logger.info(f"Started 1Hz hardware telemetry polling for session {session_id_str}")
        while session_id_str in self.active_sessions:
            active_run = self.active_sessions[session_id_str]
            if active_run.status not in ["RUNNING", "PAUSED"]:
                break

            # Collect metrics
            telem = self.collector.collect(pid=pid)

            # Collect metrics
            telem = self.collector.collect(pid=pid)
            telem["gpu_state"] = active_run.gpu_state

            # Save to database
            try:
                async with AsyncSessionLocal() as db:
                    repo = SessionRepository(db)
                    telem_schema = TelemetryData(**telem)
                    await repo.add_telemetry(session_uuid, telem_schema)
            except Exception as e:
                logger.error(f"Error persisting telemetry for session {session_id_str}: {e}")

            # Broadcast via WebSocket
            await ws_manager.broadcast_to_session(session_id_str, {
                "type": "TELEMETRY_UPDATE",
                "session_id": session_id_str,
                "telemetry": telem
            })

            # Check hardware anomalies & GPU-idle Zombie Guard
            await self._evaluate_hardware_guards(session_id_str, session_uuid, active_run, telem)

            # Check if process finished
            if active_run.pm.process and active_run.pm.process.poll() is not None:
                if active_run.status in ["CANCELLED", "PAUSED"] or active_run.zombie_triggered:
                    break

                exit_code = active_run.pm.process.poll()
                final_status = "COMPLETED" if exit_code == 0 else "FAILED"
                logger.info(f"Process for session {session_id_str} exited with code {exit_code} ({final_status})")
                
                active_run.status = final_status
                active_run.gpu_state = "Released"

                async with AsyncSessionLocal() as db:
                    repo = SessionRepository(db)
                    await repo.update_status(session_uuid, final_status, exit_code=exit_code)

                # Push completion and GPU Released events
                await ws_manager.broadcast_to_session(session_id_str, {
                    "type": "CONSOLE_LOG",
                    "session_id": session_id_str,
                    "stream": "stdout",
                    "line": f"[INFO] Training Finished with status '{final_status}'. GPU Released & VRAM Cleared."
                })

                await ws_manager.broadcast_to_session(session_id_str, {
                    "type": "GPU_RELEASED",
                    "session_id": session_id_str,
                    "gpu_state": "Released"
                })

                await ws_manager.broadcast_to_session(session_id_str, {
                    "type": "STATUS_UPDATE",
                    "session_id": session_id_str,
                    "status": final_status,
                    "exit_code": exit_code
                })

                # If training completed successfully, run post-training workflow (checkpoint, report, email, then power action)
                if final_status == "COMPLETED":
                    asyncio.create_task(
                        self._handle_training_completion(session_id_str, session_uuid, active_run.project_id)
                    )
                elif final_status == "FAILED":
                    stderr_tail = list(active_run.stderr_history[-20:])
                    asyncio.create_task(
                        self._handle_training_failure(
                            session_id_str, session_uuid, active_run.project_id, exit_code, stderr_tail
                        )
                    )

                break

            await asyncio.sleep(1.0)

    async def _handle_training_completion(self, session_id_str: str, session_uuid: UUID, project_id_str: str) -> None:
        """Execute post-training checkpointing, reporting, email notification, and configured power action."""
        try:
            async with AsyncSessionLocal() as db:
                proj_repo = ProjectRepository(db)
                sess_repo = SessionRepository(db)
                settings_svc = SettingsService(db)

                project = await proj_repo.get_by_id(UUID(project_id_str))
                session_obj = await sess_repo.get_by_id(session_uuid)
                app_settings = await settings_svc.get_settings()

                ckpt_result = await db.execute(
                    select(Checkpoint)
                    .where(Checkpoint.session_id == session_uuid)
                    .order_by(desc(Checkpoint.is_best), desc(Checkpoint.created_at))
                    .limit(1)
                )
                latest_ckpt = ckpt_result.scalars().first()

            output_dir = (project.output_dir if project and project.output_dir else None) or "./storage/outputs"
            checkpoint_dir = (project.checkpoint_dir if project and project.checkpoint_dir else None) or "./storage/checkpoints"

            ctx = ExecutionContext(
                session_id=session_id_str,
                project_id=project_id_str,
                output_dir=output_dir,
                checkpoint_dir=checkpoint_dir,
            )

            # 1. Save best model checkpoint & generate PDF report
            save_res = await action_executor.execute_action("SAVE_BEST_MODEL", {}, ctx)
            await action_executor.execute_action("GENERATE_REPORT", {}, ctx)

            if save_res.success and save_res.details.get("saved_path"):
                checkpoint_info = os.path.basename(save_res.details["saved_path"])
            elif latest_ckpt:
                checkpoint_info = f"{latest_ckpt.filename} (Epoch {latest_ckpt.epoch})"
            else:
                checkpoint_info = "No checkpoint file generated"

            # 2. Resolve automation & shutdown preferences
            project_auto = bool(project.automation_enabled) if project else True
            auto_shutdown_enabled = bool(app_settings.get("auto_shutdown_enabled", True)) and project_auto
            configured_action = str(app_settings.get("auto_shutdown_action", "SHUTDOWN")).upper()
            if configured_action not in {"SHUTDOWN", "SLEEP", "HIBERNATE"}:
                configured_action = "SHUTDOWN"
            delay_sec = max(0, int(app_settings.get("auto_shutdown_delay_sec", 30)))
            effective_action = configured_action if auto_shutdown_enabled else "NONE"

            # 3. Send email notification BEFORE triggering power action
            if app_settings.get("email_notifications_enabled", False):
                completed_at = (session_obj.end_time if session_obj and session_obj.end_time else datetime.now(timezone.utc))
                duration_str = format_duration(session_obj.start_time if session_obj else None, completed_at)
                completed_at_str = completed_at.strftime("%Y-%m-%d %H:%M:%S UTC")

                async with AsyncSessionLocal() as email_db:
                    email_res = await email_service.send_training_completed_email(
                        email_db,
                        session_id=session_uuid,
                        project_id=UUID(project_id_str) if project_id_str else None,
                        project_name=project.name if project else "TrainPilot Project",
                        model_name=project.model_name if project else "ML Model",
                        completion_status="COMPLETED",
                        duration_str=duration_str,
                        checkpoint_info=checkpoint_info,
                        completed_at_str=completed_at_str,
                        system_action=effective_action,
                        shutdown_delay_sec=delay_sec if auto_shutdown_enabled else None,
                    )

                await ws_manager.broadcast_to_session(session_id_str, {
                    "type": "EMAIL_NOTIFICATION_STATUS",
                    "session_id": session_id_str,
                    "email_status": email_res,
                })

                if email_res.get("status") == "FAILED":
                    await notification_manager.send_notification(
                        session_uuid,
                        "Email Notification Failed",
                        email_res.get("error", "Could not send completion email."),
                        channel="DESKTOP",
                    )

            # 4. Execute configured system power action only if enabled
            if auto_shutdown_enabled:
                action_map = {
                    "SHUTDOWN": "SYSTEM_SHUTDOWN",
                    "SLEEP": "SYSTEM_SLEEP",
                    "HIBERNATE": "SYSTEM_HIBERNATE",
                }
                await action_executor.execute_action(
                    action_map[configured_action],
                    {"grace_period_sec": delay_sec},
                    ctx,
                )
            else:
                logger.info(f"Automatic power action disabled for session {session_id_str}. Skipping shutdown/sleep/hibernate.")
        except Exception as e:
            logger.error(f"Error in post-training completion workflow for session {session_id_str}: {e}", exc_info=True)

    async def _load_runtime_settings(self) -> Dict[str, Any]:
        async with AsyncSessionLocal() as db:
            return await SettingsService(db).get_settings()

    async def _check_nan_loss_zombie(
        self, session_id_str: str, session_uuid: UUID, project_id_str: str, active_run: ActiveTrainingSession, line: str
    ) -> None:
        if active_run.zombie_triggered:
            return
        app_settings = await self._load_runtime_settings()
        if not app_settings.get("zombie_guard_enabled", True) or not app_settings.get("nan_loss_auto_stop", True):
            return
        await self._trigger_zombie_intervention(
            session_id_str=session_id_str,
            session_uuid=session_uuid,
            project_id_str=project_id_str,
            active_run=active_run,
            reason=f"NaN/Inf loss detected in training output: {line.strip()[:200]}",
            details={"trigger": "NAN_LOSS"},
            app_settings=app_settings,
        )

    async def _check_early_stopping_zombie(
        self, session_id_str: str, session_uuid: UUID, project_id_str: str, active_run: ActiveTrainingSession
    ) -> None:
        if active_run.zombie_triggered:
            return
        app_settings = await self._load_runtime_settings()
        if not app_settings.get("zombie_guard_enabled", True):
            return
        patience = max(1, int(app_settings.get("early_stopping_patience", 5)))
        if active_run.val_loss_increase_streak >= patience:
            await self._trigger_zombie_intervention(
                session_id_str=session_id_str,
                session_uuid=session_uuid,
                project_id_str=project_id_str,
                active_run=active_run,
                reason=f"Validation loss increased for {active_run.val_loss_increase_streak} consecutive epochs (patience={patience}).",
                details={"trigger": "EARLY_STOPPING_DIVERGENCE", "streak": str(active_run.val_loss_increase_streak)},
                app_settings=app_settings,
            )

    async def _evaluate_hardware_guards(
        self, session_id_str: str, session_uuid: UUID, active_run: ActiveTrainingSession, telem: Dict[str, Any]
    ) -> None:
        try:
            app_settings = await self._load_runtime_settings()
            email_enabled = bool(app_settings.get("email_notifications_enabled", False)) and bool(
                app_settings.get("failure_anomaly_email_enabled", True)
            )

            # 1. GPU Overheating alert
            gpu_temp = telem.get("gpu_temperature_c")
            overheat_c = float(app_settings.get("gpu_overheat_threshold_c", 88.0))
            if gpu_temp is not None and gpu_temp >= overheat_c and not active_run.overheat_alert_sent:
                active_run.overheat_alert_sent = True
                await ws_manager.broadcast_to_session(session_id_str, {
                    "type": "CONSOLE_LOG",
                    "session_id": session_id_str,
                    "stream": "stderr",
                    "line": f"[ALERT] GPU Overheating detected: {gpu_temp}°C (threshold {overheat_c}°C).",
                })
                if email_enabled:
                    await self._send_anomaly_email(
                        session_uuid=session_uuid,
                        project_id_str=active_run.project_id,
                        notification_type="GPU_OVERHEATING",
                        alert_title="GPU Overheating Warning",
                        reason=f"GPU temperature reached {gpu_temp:.1f}°C (configured threshold: {overheat_c:.1f}°C).",
                        action_taken="ALERT_ONLY",
                        details={"GPU Temperature": f"{gpu_temp:.1f}°C", "Threshold": f"{overheat_c:.1f}°C"},
                    )

            # 2. Low Disk Space alert
            disk_free_bytes = telem.get("disk_free_space_bytes")
            low_disk_gb = float(app_settings.get("low_disk_threshold_gb", 5.0))
            if disk_free_bytes is not None:
                free_gb = disk_free_bytes / (1024 ** 3)
                if free_gb <= low_disk_gb and not active_run.low_disk_alert_sent:
                    active_run.low_disk_alert_sent = True
                    await ws_manager.broadcast_to_session(session_id_str, {
                        "type": "CONSOLE_LOG",
                        "session_id": session_id_str,
                        "stream": "stderr",
                        "line": f"[ALERT] Low disk space: {free_gb:.2f} GB free (threshold {low_disk_gb:.1f} GB).",
                    })
                    if email_enabled:
                        await self._send_anomaly_email(
                            session_uuid=session_uuid,
                            project_id_str=active_run.project_id,
                            notification_type="LOW_DISK_SPACE",
                            alert_title="Low Disk Space Warning",
                            reason=f"Available disk space dropped to {free_gb:.2f} GB (threshold: {low_disk_gb:.1f} GB).",
                            action_taken="ALERT_ONLY",
                            details={"Free Disk Space": f"{free_gb:.2f} GB", "Threshold": f"{low_disk_gb:.1f} GB"},
                        )

            # 3. Stalled GPU / Dataloader Zombie Guard (GPU util < 2% for N minutes when GPU exists)
            gpu_total_mb = telem.get("gpu_memory_total_mb") or 0
            gpu_util = telem.get("gpu_utilization_pct")
            if (
                app_settings.get("zombie_guard_enabled", True)
                and not active_run.zombie_triggered
                and active_run.status == "RUNNING"
                and gpu_total_mb > 0
                and gpu_util is not None
            ):
                if gpu_util < 2.0:
                    if active_run.gpu_idle_since is None:
                        active_run.gpu_idle_since = time.time()
                    else:
                        idle_timeout_sec = max(1, int(app_settings.get("gpu_idle_timeout_min", 10))) * 60
                        elapsed_idle = time.time() - active_run.gpu_idle_since
                        if elapsed_idle >= idle_timeout_sec:
                            await self._trigger_zombie_intervention(
                                session_id_str=session_id_str,
                                session_uuid=session_uuid,
                                project_id_str=active_run.project_id,
                                active_run=active_run,
                                reason=f"GPU utilization remained below 2% for {int(elapsed_idle // 60)} minutes (stalled dataloader or hung process).",
                                details={"trigger": "GPU_IDLE_STALL", "idle_seconds": str(int(elapsed_idle))},
                                app_settings=app_settings,
                            )
                else:
                    active_run.gpu_idle_since = None
        except Exception as e:
            logger.error(f"Error evaluating hardware guards for session {session_id_str}: {e}")

    async def _trigger_zombie_intervention(
        self,
        *,
        session_id_str: str,
        session_uuid: UUID,
        project_id_str: str,
        active_run: ActiveTrainingSession,
        reason: str,
        details: Dict[str, str],
        app_settings: Dict[str, Any],
    ) -> None:
        if active_run.zombie_triggered:
            return
        active_run.zombie_triggered = True

        action = str(app_settings.get("zombie_action", "TERMINATE")).upper()
        if action == "PAUSE":
            await active_run.pm.pause_process()
            new_status = "PAUSED"
            action_label = "PAUSED"
        else:
            await active_run.pm.stop_process()
            new_status = "CANCELLED"
            action_label = "TERMINATED"
            active_run.gpu_state = "Released"

        active_run.status = new_status
        async with AsyncSessionLocal() as db:
            repo = SessionRepository(db)
            await repo.update_status(session_uuid, new_status)

        await ws_manager.broadcast_to_session(session_id_str, {
            "type": "CONSOLE_LOG",
            "session_id": session_id_str,
            "stream": "stderr",
            "line": f"[ZOMBIE GUARD] {action_label} training run: {reason}",
        })
        await ws_manager.broadcast_to_session(session_id_str, {
            "type": "STATUS_UPDATE",
            "session_id": session_id_str,
            "status": new_status,
        })
        await ws_manager.broadcast_to_session(session_id_str, {
            "type": "ZOMBIE_INTERVENTION",
            "session_id": session_id_str,
            "action": action_label,
            "reason": reason,
        })

        if app_settings.get("email_notifications_enabled", False) and app_settings.get("failure_anomaly_email_enabled", True):
            await self._send_anomaly_email(
                session_uuid=session_uuid,
                project_id_str=project_id_str,
                notification_type="ZOMBIE_STOPPED",
                alert_title=f"Zombie Run {action_label.title()}",
                reason=reason,
                action_taken=action_label,
                details=details,
            )

    async def _handle_training_failure(
        self,
        session_id_str: str,
        session_uuid: UUID,
        project_id_str: str,
        exit_code: int,
        stderr_tail: List[str],
    ) -> None:
        try:
            app_settings = await self._load_runtime_settings()
            if not app_settings.get("email_notifications_enabled", False) or not app_settings.get("failure_anomaly_email_enabled", True):
                return
            await self._send_anomaly_email(
                session_uuid=session_uuid,
                project_id_str=project_id_str,
                notification_type="TRAINING_FAILED",
                alert_title="Model Training Failed",
                reason=f"Training subprocess exited unexpectedly with code {exit_code}.",
                action_taken="FAILED",
                stderr_lines=stderr_tail,
                details={"Exit Code": str(exit_code)},
            )
        except Exception as e:
            logger.error(f"Error handling training failure email for session {session_id_str}: {e}")

    async def _handle_training_stopped(
        self,
        session_id_str: str,
        session_uuid: UUID,
        project_id_str: str,
        *,
        reason: str,
        action_taken: str,
        exit_code: int,
        stderr_tail: List[str],
    ) -> None:
        try:
            app_settings = await self._load_runtime_settings()
            if not app_settings.get("email_notifications_enabled", False) or not app_settings.get("failure_anomaly_email_enabled", True):
                return
            await self._send_anomaly_email(
                session_uuid=session_uuid,
                project_id_str=project_id_str,
                notification_type="TRAINING_STOPPED",
                alert_title=f"Model Training {action_taken.title()}",
                reason=reason,
                action_taken=action_taken,
                stderr_lines=stderr_tail or None,
                details={"Exit Code": str(exit_code)},
            )
        except Exception as e:
            logger.error(f"Error handling training stopped email for session {session_id_str}: {e}")

    async def _send_anomaly_email(
        self,
        *,
        session_uuid: UUID,
        project_id_str: str,
        notification_type: str,
        alert_title: str,
        reason: str,
        action_taken: str,
        stderr_lines: Optional[List[str]] = None,
        details: Optional[Dict[str, str]] = None,
    ) -> None:
        async with AsyncSessionLocal() as db:
            proj = await ProjectRepository(db).get_by_id(UUID(project_id_str)) if project_id_str else None
            await email_service.send_failure_or_anomaly_email(
                db,
                session_id=session_uuid,
                project_id=UUID(project_id_str) if project_id_str else None,
                project_name=proj.name if proj else "TrainPilot Project",
                model_name=proj.model_name if proj else "ML Model",
                notification_type=notification_type,
                alert_title=alert_title,
                reason=reason,
                action_taken=action_taken,
                stderr_lines=stderr_lines,
                details=details,
            )

    async def pause_training(self, session_id: str) -> bool:
        active_run = self.active_sessions.get(session_id)
        if not active_run:
            return False
        success = await active_run.pm.pause_process()
        if success:
            active_run.status = "PAUSED"
            async with AsyncSessionLocal() as db:
                repo = SessionRepository(db)
                await repo.update_status(UUID(session_id), "PAUSED")
            await ws_manager.broadcast_to_session(session_id, {"type": "STATUS_UPDATE", "session_id": session_id, "status": "PAUSED"})
        return success

    async def resume_training(self, session_id: str) -> bool:
        active_run = self.active_sessions.get(session_id)
        if not active_run:
            return False
        success = await active_run.pm.resume_process()
        if success:
            active_run.status = "RUNNING"
            async with AsyncSessionLocal() as db:
                repo = SessionRepository(db)
                await repo.update_status(UUID(session_id), "RUNNING")
            await ws_manager.broadcast_to_session(session_id, {"type": "STATUS_UPDATE", "session_id": session_id, "status": "RUNNING"})
        return success

    async def stop_training(self, session_id: str) -> int:
        active_run = self.active_sessions.get(session_id)
        if not active_run:
            return -1
        exit_code = await active_run.pm.stop_process()
        active_run.status = "CANCELLED"
        async with AsyncSessionLocal() as db:
            repo = SessionRepository(db)
            await repo.update_status(UUID(session_id), "CANCELLED", exit_code=exit_code)

        await ws_manager.broadcast_to_session(session_id, {"type": "STATUS_UPDATE", "session_id": session_id, "status": "CANCELLED", "exit_code": exit_code})
        stderr_tail = list(active_run.stderr_history[-20:])
        proj_id = active_run.project_id
        self.active_sessions.pop(session_id, None)
        asyncio.create_task(
            self._handle_training_stopped(
                session_id, UUID(session_id), proj_id,
                reason="Training process was stopped.",
                action_taken="STOPPED",
                exit_code=exit_code,
                stderr_tail=stderr_tail,
            )
        )
        return exit_code

    async def kill_process(self, session_id: str) -> bool:
        active_run = self.active_sessions.get(session_id)
        if not active_run:
            return False
        exit_code = await active_run.pm.stop_process()
        active_run.status = "CANCELLED"
        active_run.gpu_state = "Released"
        async with AsyncSessionLocal() as db:
            repo = SessionRepository(db)
            await repo.update_status(UUID(session_id), "CANCELLED", exit_code=exit_code)

        await ws_manager.broadcast_to_session(session_id, {"type": "STATUS_UPDATE", "session_id": session_id, "status": "CANCELLED", "exit_code": exit_code})
        await ws_manager.broadcast_to_session(session_id, {"type": "GPU_RELEASED", "session_id": session_id, "gpu_state": "Released"})
        await ws_manager.broadcast_to_session(session_id, {"type": "CONSOLE_LOG", "session_id": session_id, "stream": "stdout", "line": "[INFO] Process force killed. GPU Released."})
        stderr_tail = list(active_run.stderr_history[-20:])
        proj_id = active_run.project_id
        self.active_sessions.pop(session_id, None)
        asyncio.create_task(
            self._handle_training_stopped(
                session_id, UUID(session_id), proj_id,
                reason="Training process was manually killed by the user.",
                action_taken="KILLED",
                exit_code=exit_code,
                stderr_tail=stderr_tail,
            )
        )
        return True

    async def release_gpu(self, session_id: str) -> bool:
        active_run = self.active_sessions.get(session_id)
        if active_run:
            active_run.gpu_state = "Released"
        await ws_manager.broadcast_to_session(session_id, {"type": "GPU_RELEASED", "session_id": session_id, "gpu_state": "Released"})
        await ws_manager.broadcast_to_session(session_id, {"type": "CONSOLE_LOG", "session_id": session_id, "stream": "stdout", "line": "[INFO] Manual GPU Resource Release Triggered. VRAM Cleared & Allocated State Released."})
        return True

    async def restart_training(self, session_id: str) -> Dict[str, Any]:
        active_run = self.active_sessions.get(session_id)
        proj_id = active_run.project_id if active_run else None

        if active_run:
            await self.stop_training(session_id)

        if not proj_id:
            async with AsyncSessionLocal() as db:
                repo = SessionRepository(db)
                sess = await repo.get_by_id(UUID(session_id))
                if not sess:
                    raise ValueError(f"Session '{session_id}' not found.")
                proj_id = str(sess.project_id)

        return await self.start_training(project_id=UUID(proj_id))

training_manager = TrainingManager()

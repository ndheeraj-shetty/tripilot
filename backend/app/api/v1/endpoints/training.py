from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, status
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Dict, Any, Optional
from uuid import UUID
from pydantic import BaseModel

from app.core.logging_config import logger
from app.core.database import get_db
from app.services.training_manager import training_manager
from app.repositories.session_repo import SessionRepository
from app.websockets.ws_manager import ws_manager

router = APIRouter(prefix="/training", tags=["Training Management"])

class StartTrainingRequest(BaseModel):
    project_id: UUID
    session_name: Optional[str] = None
    hyperparameters: Optional[Dict[str, Any]] = None
    extra_args: Optional[List[str]] = None

class SessionActionRequest(BaseModel):
    session_id: UUID

@router.post("/start", status_code=status.HTTP_201_CREATED)
async def start_training(req: StartTrainingRequest):
    logger.info(f"[STEP 1/6] API Request received for POST /training/start - project_id: {req.project_id}, session_name: {req.session_name}")
    try:
        res = await training_manager.start_training(
            project_id=req.project_id,
            session_name=req.session_name,
            hyperparameters=req.hyperparameters,
            extra_args=req.extra_args
        )
        logger.info(f"[STEP 6/6] Training session started successfully - session_id: {res.get('session_id')}, PID: {res.get('pid')}")
        return res
    except ValueError as ve:
        logger.warning(f"Validation failed starting training for project {req.project_id}: {ve}")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        import traceback
        tb_str = traceback.format_exc()
        logger.error(f"Error starting training for project {req.project_id}: {e}\n{tb_str}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Failed to start training: {str(e)}")

@router.post("/pause")
async def pause_training(req: SessionActionRequest):
    success = await training_manager.pause_training(str(req.session_id))
    if not success:
        raise HTTPException(status_code=400, detail="Failed to pause session or session not active.")
    return {"status": "PAUSED", "session_id": str(req.session_id)}

@router.post("/resume")
async def resume_training(req: SessionActionRequest):
    success = await training_manager.resume_training(str(req.session_id))
    if not success:
        raise HTTPException(status_code=400, detail="Failed to resume session or session not active.")
    return {"status": "RUNNING", "session_id": str(req.session_id)}

@router.post("/stop")
async def stop_training(req: SessionActionRequest):
    exit_code = await training_manager.stop_training(str(req.session_id))
    return {"status": "CANCELLED", "session_id": str(req.session_id), "exit_code": exit_code}

@router.post("/kill")
async def kill_training(req: SessionActionRequest):
    success = await training_manager.kill_process(str(req.session_id))
    return {"status": "CANCELLED", "session_id": str(req.session_id), "success": success}

@router.post("/release-gpu")
async def release_gpu(req: SessionActionRequest):
    success = await training_manager.release_gpu(str(req.session_id))
    return {"status": "RELEASED", "session_id": str(req.session_id), "success": success}

@router.get("/shutdown-status")
async def get_shutdown_status(session_id: Optional[str] = None):
    from app.automation.safety_manager import safety_manager
    return safety_manager.get_countdown_status(session_id)

@router.post("/cancel-shutdown")
async def cancel_shutdown(req: SessionActionRequest):
    from app.automation.safety_manager import safety_manager
    sid = str(req.session_id)
    cancelled = safety_manager.cancel_countdown(sid)
    await ws_manager.broadcast_to_session(sid, {
        "type": "AUTOMATION_COUNTDOWN",
        "session_id": sid,
        "action": "SHUTDOWN",
        "remaining_sec": None,
        "status": "CANCELLED"
    })
    await ws_manager.broadcast_to_session(sid, {
        "type": "CONSOLE_LOG",
        "session_id": sid,
        "stream": "stdout",
        "line": "[INFO] Automatic shutdown cancelled. The system will remain running."
    })
    return {
        "status": "CANCELLED",
        "session_id": sid,
        "cancelled": cancelled,
        "message": "Automatic shutdown cancelled. The system will remain running."
    }

@router.post("/shutdown-now")
async def shutdown_now(req: SessionActionRequest):
    from app.automation.safety_manager import safety_manager
    sid = str(req.session_id)
    await ws_manager.broadcast_to_session(sid, {
        "type": "AUTOMATION_COUNTDOWN",
        "session_id": sid,
        "action": "SHUTDOWN",
        "remaining_sec": 0,
        "status": "INITIATING"
    })
    success = safety_manager.execute_immediately(sid)
    return {"status": "SHUTDOWN_INITIATED", "session_id": sid, "success": success}

@router.post("/restart")
async def restart_training(req: SessionActionRequest):
    try:
        res = await training_manager.restart_training(str(req.session_id))
        return res
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to restart training: {str(e)}")

@router.get("/status")
async def get_training_status(session_id: UUID, db: AsyncSession = Depends(get_db)):
    sid_str = str(session_id)
    if sid_str in training_manager.active_sessions:
        run = training_manager.active_sessions[sid_str]
        return {
            "session_id": sid_str,
            "status": run.status,
            "pid": run.pid,
            "is_active": True
        }
    repo = SessionRepository(db)
    sess = await repo.get_by_id(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {
        "session_id": sid_str,
        "status": sess.status,
        "pid": sess.pid,
        "exit_code": sess.exit_code,
        "is_active": False
    }

@router.get("/logs")
async def get_training_logs(session_id: UUID, limit: int = 500, db: AsyncSession = Depends(get_db)):
    from sqlalchemy import text
    sid_str = str(session_id)
    if sid_str in training_manager.active_sessions:
        return {"logs": training_manager.active_sessions[sid_str].logs_history[-limit:]}

    try:
        result = await db.execute(
            text("SELECT stream, log_line, timestamp FROM session_logs WHERE session_id = :sid ORDER BY id ASC LIMIT :lim"),
            {"sid": sid_str, "lim": limit},
        )
        logs = [f"[{row[0].upper()}] {row[1]}" for row in result.fetchall()]
        return {"logs": logs}
    except Exception:
        return {"logs": []}

@router.get("/sessions")
async def list_training_sessions(
    project_id: Optional[UUID] = None,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy import desc, func, select
    from app.domain.models.models import Metric, SystemTelemetry
    from app.repositories.project_repo import ProjectRepository
    from app.services.settings_service import SettingsService

    app_settings = await SettingsService(db).get_settings()
    elec_rate = float(app_settings.get("electricity_rate_per_kwh", 0.15))
    cloud_rate = float(app_settings.get("cloud_gpu_rate_per_hr", 2.50))

    repo = SessionRepository(db)
    proj_repo = ProjectRepository(db)
    sessions = await repo.list_sessions(project_id=project_id, limit=limit)
    projects_cache: Dict[UUID, Any] = {}
    items = []
    for s in sessions:
        if s.project_id not in projects_cache:
            projects_cache[s.project_id] = await proj_repo.get_by_id(s.project_id)
        proj = projects_cache[s.project_id]

        # Fetch latest metric for summary
        latest_metric_res = await db.execute(
            select(Metric)
            .where(Metric.session_id == s.id)
            .order_by(desc(Metric.epoch), desc(Metric.id))
            .limit(1)
        )
        latest_m = latest_metric_res.scalars().first()

        # Fetch latest evaluation metric if latest row only had train loss
        eval_name = latest_m.eval_metric_name if latest_m else None
        eval_val = (
            latest_m.eval_metric_value
            if latest_m and latest_m.eval_metric_value is not None
            else (latest_m.accuracy if latest_m else None)
        )
        if eval_val is None:
            eval_res = await db.execute(
                select(Metric)
                .where(
                    Metric.session_id == s.id,
                    (Metric.eval_metric_value.isnot(None)) | (Metric.accuracy.isnot(None)),
                )
                .order_by(desc(Metric.epoch), desc(Metric.id))
                .limit(1)
            )
            eval_m = eval_res.scalars().first()
            if eval_m:
                eval_name = eval_m.eval_metric_name
                eval_val = eval_m.eval_metric_value if eval_m.eval_metric_value is not None else eval_m.accuracy

        duration_sec = None
        if s.start_time and s.end_time:
            st = s.start_time
            et = s.end_time
            if st.tzinfo is None and et.tzinfo is not None:
                st = st.replace(tzinfo=et.tzinfo)
            elif et.tzinfo is None and st.tzinfo is not None:
                et = et.replace(tzinfo=st.tzinfo)
            duration_sec = max(0, int((et - st).total_seconds()))

        avg_watts_res = await db.execute(
            select(func.avg(SystemTelemetry.gpu_power_draw_watts)).where(
                SystemTelemetry.session_id == s.id,
                SystemTelemetry.gpu_power_draw_watts.isnot(None),
            )
        )
        avg_watts = avg_watts_res.scalar()
        duration_hrs = (duration_sec / 3600.0) if duration_sec is not None else 0.0
        energy_kwh = round((float(avg_watts) / 1000.0) * duration_hrs, 5) if avg_watts is not None and duration_sec is not None else None
        electricity_cost = round(energy_kwh * elec_rate, 4) if energy_kwh is not None else None
        cloud_cost = round(duration_hrs * cloud_rate, 4) if duration_sec is not None else None
        if cloud_cost is not None and electricity_cost is not None:
            money_saved = round(max(0.0, cloud_cost - electricity_cost), 4)
        elif cloud_cost is not None and s.status == "COMPLETED":
            money_saved = round(cloud_cost, 4)
        else:
            money_saved = 0.0

        items.append({
            "id": str(s.id),
            "project_id": str(s.project_id),
            "project_name": proj.name if proj else "Unknown Project",
            "framework": proj.framework if proj else "Unknown",
            "model_name": proj.model_name if proj else "Unknown",
            "dataset_path": proj.dataset_path if proj else "N/A",
            "session_name": s.session_name,
            "status": s.status,
            "exit_code": s.exit_code,
            "start_time": s.start_time.isoformat() if s.start_time else None,
            "end_time": s.end_time.isoformat() if s.end_time else None,
            "created_at": s.created_at.isoformat() if s.created_at else None,
            "duration_sec": duration_sec,
            "final_loss": latest_m.loss if latest_m else None,
            "final_val_loss": latest_m.val_loss if latest_m else None,
            "eval_metric_name": eval_name,
            "eval_metric_value": eval_val,
            "avg_gpu_power_watts": round(float(avg_watts), 2) if avg_watts is not None else None,
            "energy_kwh": energy_kwh,
            "electricity_cost": electricity_cost,
            "cloud_cost": cloud_cost,
            "money_saved": money_saved,
        })
    return {"sessions": items}

@router.get("/metrics")
async def get_training_metrics(session_id: UUID, limit: int = 500, db: AsyncSession = Depends(get_db)):
    from app.repositories.project_repo import ProjectRepository
    repo = SessionRepository(db)
    sess = await repo.get_by_id(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Training session not found.")
    proj = await ProjectRepository(db).get_by_id(sess.project_id)
    metrics = await repo.get_session_metrics(session_id, limit=limit)
    serialized = [
        {
            "id": m.id,
            "training_run_id": str(m.session_id),
            "project_id": str(sess.project_id),
            "epoch": m.epoch,
            "step": m.step,
            "loss": m.loss,
            "val_loss": m.val_loss,
            "accuracy": m.accuracy,
            "eval_metric_name": m.eval_metric_name,
            "eval_metric_value": m.eval_metric_value,
            "extra_metrics": m.extra_metrics or {},
            "total_epochs": (m.extra_metrics or {}).get("total_epochs"),
            "current_batch": (m.extra_metrics or {}).get("current_batch", m.step),
            "total_batches": (m.extra_metrics or {}).get("total_batches"),
            "progress_pct": (m.extra_metrics or {}).get("progress_pct"),
            "learning_rate": m.learning_rate,
            "step_time_ms": m.step_time_ms,
            "timestamp": m.timestamp.isoformat() if m.timestamp else None,
        }
        for m in metrics
    ]
    return {
        "session": {
            "id": str(sess.id),
            "project_id": str(sess.project_id),
            "project_name": proj.name if proj else "Unknown Project",
            "framework": proj.framework if proj else "Unknown",
            "model_name": proj.model_name if proj else "Unknown",
            "session_name": sess.session_name,
            "status": sess.status,
            "pid": sess.pid,
            "exit_code": sess.exit_code,
            "start_time": sess.start_time.isoformat() if sess.start_time else None,
            "end_time": sess.end_time.isoformat() if sess.end_time else None,
        },
        "metrics": serialized,
    }

@router.websocket("/ws/{session_id}")
async def websocket_session_endpoint(websocket: WebSocket, session_id: str):
    await ws_manager.connect(websocket, session_id)
    try:
        while True:
            # Keep connection alive
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket, session_id)

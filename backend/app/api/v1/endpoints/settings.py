from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Dict, Any, Optional
from uuid import UUID

from app.core.database import get_db
from app.services.settings_service import SettingsService
from app.services.email_service import email_service

router = APIRouter(prefix="/settings", tags=["Settings"])

class TestEmailPayload(BaseModel):
    recipient_email: Optional[str] = None

@router.get("", response_model=Dict[str, Any])
async def get_settings(db: AsyncSession = Depends(get_db)):
    service = SettingsService(db)
    return await service.get_settings()

@router.put("", response_model=Dict[str, Any])
async def update_settings(payload: Dict[str, Any], db: AsyncSession = Depends(get_db)):
    service = SettingsService(db)
    return await service.update_settings(payload)

@router.post("/test-email", response_model=Dict[str, Any])
async def send_test_email(payload: Optional[TestEmailPayload] = None, db: AsyncSession = Depends(get_db)):
    recipient = payload.recipient_email if payload else None
    return await email_service.send_test_email(db, recipient_email=recipient)

@router.get("/email-notifications", response_model=Dict[str, Any])
async def get_email_notifications(
    limit: int = 20,
    session_id: Optional[UUID] = None,
    db: AsyncSession = Depends(get_db),
):
    logs = await email_service.get_recent_logs(db, limit=limit, session_id=session_id)
    latest = logs[0] if logs else None
    return {"logs": logs, "latest": latest}

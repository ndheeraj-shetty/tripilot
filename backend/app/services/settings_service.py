from typing import Dict, Any
from sqlalchemy.ext.asyncio import AsyncSession
from app.repositories.config_repo import ConfigurationRepository
from app.core.config import settings
from app.services.email_service import email_service

READ_ONLY_SETTINGS_KEYS = {"smtp_status"}

class SettingsService:
    def __init__(self, db: AsyncSession):
        self.repo = ConfigurationRepository(db)

    async def get_settings(self) -> Dict[str, Any]:
        stored_configs = await self.repo.get_all()
        # Merge with application defaults
        merged = {
            "theme": settings.THEME,
            "app_env": settings.APP_ENV,
            "default_output_folder": settings.DEFAULT_OUTPUT_FOLDER,
            "default_checkpoint_folder": settings.DEFAULT_CHECKPOINT_FOLDER,
            "postgres_server": settings.POSTGRES_SERVER,
            "postgres_port": settings.POSTGRES_PORT,
            "postgres_db": settings.POSTGRES_DB,
            "email_notifications_enabled": settings.EMAIL_NOTIFICATIONS_ENABLED,
            "owner_email": settings.OWNER_EMAIL or "",
            "auto_shutdown_enabled": settings.AUTO_SHUTDOWN_ENABLED,
            "auto_shutdown_action": settings.AUTO_SHUTDOWN_ACTION,
            "auto_shutdown_delay_sec": settings.AUTO_SHUTDOWN_DELAY_SEC,
            "electricity_rate_per_kwh": settings.ELECTRICITY_RATE_PER_KWH,
            "cloud_gpu_rate_per_hr": settings.CLOUD_GPU_RATE_PER_HR,
            "zombie_guard_enabled": settings.ZOMBIE_GUARD_ENABLED,
            "zombie_action": settings.ZOMBIE_ACTION,
            "nan_loss_auto_stop": settings.NAN_LOSS_AUTO_STOP,
            "gpu_idle_timeout_min": settings.GPU_IDLE_TIMEOUT_MIN,
            "early_stopping_patience": settings.EARLY_STOPPING_PATIENCE,
            "gpu_overheat_threshold_c": settings.GPU_OVERHEAT_THRESHOLD_C,
            "low_disk_threshold_gb": settings.LOW_DISK_THRESHOLD_GB,
            "failure_anomaly_email_enabled": settings.FAILURE_ANOMALY_EMAIL_ENABLED,
        }
        merged.update(stored_configs)
        merged["smtp_status"] = email_service.get_smtp_status()
        return merged

    async def update_settings(self, new_settings: Dict[str, Any]) -> Dict[str, Any]:
        for key, val in new_settings.items():
            if key in READ_ONLY_SETTINGS_KEYS:
                continue
            await self.repo.set_key(key, val)
        return await self.get_settings()

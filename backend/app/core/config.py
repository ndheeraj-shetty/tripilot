import os
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Optional

class Settings(BaseSettings):
    PROJECT_NAME: str = "Zombie Run Cost Killer"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"
    APP_ENV: str = "development"
    
    # Database
    POSTGRES_SERVER: str = "localhost"
    POSTGRES_USER: str = "trainpilot"
    POSTGRES_PASSWORD: str = "trainpilot_secret_pass"
    POSTGRES_DB: str = "trainpilot_db"
    POSTGRES_PORT: str = "5432"
    
    @property
    def ASYNC_DATABASE_URL(self) -> str:
        return f"postgresql+asyncpg://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@{self.POSTGRES_SERVER}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"

    @property
    def SYNC_DATABASE_URL(self) -> str:
        return f"postgresql://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@{self.POSTGRES_SERVER}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"

    # Defaults
    STORAGE_BASE_DIR: str = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "storage"))
    DEFAULT_OUTPUT_FOLDER: str = "./storage/outputs"
    DEFAULT_CHECKPOINT_FOLDER: str = "./storage/checkpoints"
    THEME: str = "dark"

    # Email / SMTP Settings (loaded from environment variables)
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USE_TLS: bool = True
    SMTP_USER: Optional[str] = None
    SMTP_PASSWORD: Optional[str] = None
    SMTP_FROM_EMAIL: Optional[str] = None
    SMTP_FROM_NAME: str = "TrainPilot"
    SMTP_TIMEOUT_SEC: int = 15

    # Default Email & Automation Preferences
    EMAIL_NOTIFICATIONS_ENABLED: bool = False
    OWNER_EMAIL: Optional[str] = None
    AUTO_SHUTDOWN_ENABLED: bool = True
    AUTO_SHUTDOWN_ACTION: str = "SHUTDOWN"
    AUTO_SHUTDOWN_DELAY_SEC: int = 30

    # Cost Calculator & Zombie Guard Defaults
    ELECTRICITY_RATE_PER_KWH: float = 0.15
    CLOUD_GPU_RATE_PER_HR: float = 2.50
    ZOMBIE_GUARD_ENABLED: bool = True
    ZOMBIE_ACTION: str = "TERMINATE"
    NAN_LOSS_AUTO_STOP: bool = True
    GPU_IDLE_TIMEOUT_MIN: int = 10
    EARLY_STOPPING_PATIENCE: int = 5
    GPU_OVERHEAT_THRESHOLD_C: float = 88.0
    LOW_DISK_THRESHOLD_GB: float = 5.0
    FAILURE_ANOMALY_EMAIL_ENABLED: bool = True

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

settings = Settings()

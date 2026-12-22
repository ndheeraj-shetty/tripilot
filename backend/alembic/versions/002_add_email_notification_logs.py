"""Add email_notification_logs table

Revision ID: 002_email_notifications
Revises: 001_initial_schema
Create Date: 2026-12-22 15:30:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "002_email_notifications"
down_revision: Union[str, None] = "001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "email_notification_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("training_sessions.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("recipient_email", sa.String(length=255), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("notification_type", sa.String(length=50), nullable=False, server_default="TRAINING_COMPLETED"),
        sa.Column("system_action", sa.String(length=50), nullable=True),
        sa.Column("shutdown_delay_sec", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=False, server_default="PENDING"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_email_notification_logs_session_id", "email_notification_logs", ["session_id"])
    op.create_index("ix_email_notification_logs_project_id", "email_notification_logs", ["project_id"])
    op.create_index("ix_email_notification_logs_notification_type", "email_notification_logs", ["notification_type"])
    op.create_index("ix_email_notification_logs_status", "email_notification_logs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_email_notification_logs_status", table_name="email_notification_logs")
    op.drop_index("ix_email_notification_logs_notification_type", table_name="email_notification_logs")
    op.drop_index("ix_email_notification_logs_project_id", table_name="email_notification_logs")
    op.drop_index("ix_email_notification_logs_session_id", table_name="email_notification_logs")
    op.drop_table("email_notification_logs")

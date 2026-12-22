"""Add eval_metric_name, eval_metric_value, extra_metrics to metrics

Revision ID: 003_metric_eval_fields
Revises: 002_email_notifications
Create Date: 2026-12-22 22:45:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "003_metric_eval_fields"
down_revision: Union[str, None] = "002_email_notifications"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("metrics", sa.Column("eval_metric_name", sa.String(length=50), nullable=True))
    op.add_column("metrics", sa.Column("eval_metric_value", sa.Double(), nullable=True))
    op.add_column("metrics", sa.Column("extra_metrics", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("metrics", "extra_metrics")
    op.drop_column("metrics", "eval_metric_value")
    op.drop_column("metrics", "eval_metric_name")

"""sales leads: leads, follow-ups, ownership logs, operation logs

Revision ID: 0001_sales_leads
Revises:
Create Date: 2026-12-07
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_sales_leads"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def _audit_columns() -> list[sa.Column]:
    return [
        sa.Column("org_id", UUID, nullable=False, index=True),
        sa.Column("site_id", UUID, nullable=False, index=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", UUID, nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        "sales_leads",
        sa.Column("id", UUID, primary_key=True),
        *_audit_columns(),
        sa.Column("company_name", sa.String(200), nullable=False),
        sa.Column("uscc", sa.String(18), nullable=True),
        sa.Column("contact_name", sa.String(64), nullable=True),
        sa.Column("contact_mobile", sa.String(32), nullable=True),
        sa.Column("source_channel", sa.String(32), nullable=False),
        sa.Column("intent_space_type", sa.String(32), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("owner_id", UUID, nullable=True),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_follow_up_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stage_entered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("service_end_date", sa.Date(), nullable=True),
    )
    op.create_index("ix_sales_leads_owner_id", "sales_leads", ["owner_id"])
    op.create_index("ix_sales_leads_stage", "sales_leads", ["stage"])
    op.create_index("ix_sales_leads_deleted_at", "sales_leads", ["deleted_at"])
    op.create_index(
        "ix_sales_leads_org_stage_entered", "sales_leads", ["org_id", "stage", "stage_entered_at"]

    )

    op.create_table(
        "sales_lead_follow_ups",
        sa.Column("id", UUID, primary_key=True),
        *_audit_columns(),
        sa.Column("lead_id", UUID, sa.ForeignKey("sales_leads.id"), nullable=False, index=True),
        sa.Column("followed_by", UUID, nullable=True),
        sa.Column("followed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("method", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
    )
    op.create_index("ix_follow_ups_lead_time", "sales_lead_follow_ups", ["lead_id", "followed_at"])

    op.create_table(
        "sales_lead_ownership_logs",
        sa.Column("id", UUID, primary_key=True),
        *_audit_columns(),
        sa.Column("lead_id", UUID, sa.ForeignKey("sales_leads.id"), nullable=False, index=True),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("from_stage", sa.String(32), nullable=True),
        sa.Column("to_stage", sa.String(32), nullable=True),
        sa.Column("from_owner_id", UUID, nullable=True),
        sa.Column("to_owner_id", UUID, nullable=True),
        sa.Column("operator_id", UUID, nullable=True),
        sa.Column("remark", sa.String(200), nullable=True),
    )

    op.create_table(
        "sales_lead_operation_logs",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("org_id", UUID, nullable=False, index=True),
        sa.Column("site_id", UUID, nullable=False),
        sa.Column("lead_id", UUID, nullable=True, index=True),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("operator_id", UUID, nullable=True),
        sa.Column("operator_role", sa.String(32), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", UUID, nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("sales_lead_operation_logs")
    op.drop_table("sales_lead_ownership_logs")
    op.drop_table("sales_lead_follow_ups")
    op.drop_table("sales_leads")

"""建编号计数表（并发不重号的关键表）

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-30
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 主键是 (site_id, period)：同一场地同一个月只有一行，
    # 审批时 SELECT ... FOR UPDATE 锁住该行再自增，
    # 因此并发审批请求拿到的流水号既不重复也不跳号。
    op.create_table(
        "quote_number_counter",
        sa.Column("site_id", sa.String(36), nullable=False),
        sa.Column("period", sa.String(6), nullable=False),
        sa.Column("last_seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("site_id", "period"),
    )


def downgrade() -> None:
    op.drop_table("quote_number_counter")
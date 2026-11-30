"""建报价单、规则表与操作留痕表

Revision ID: 0001
Revises:
Create Date: 2026-11-30
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None

JSONB = sa.JSON().with_variant(postgresql.JSONB, 'postgresql')


def _audit_columns() -> list:
    '''统一业务字段：id/org_id/site_id/created_at/created_by/updated_at/deleted_at。'''
    return [
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('org_id', sa.String(36), nullable=False),
        sa.Column('site_id', sa.String(36), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_by', sa.String(64), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        'quote_rule_set',
        *_audit_columns(),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('member_rates', JSONB, nullable=False),
        sa.Column('line_rates', JSONB, nullable=False),
        sa.Column('contract_discounts', JSONB, nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('site_id', 'version', name='uq_quote_rule_set_site_version'),
    )
    op.create_index('ix_quote_rule_set_org_id', 'quote_rule_set', ['org_id'])
    op.create_index('ix_quote_rule_set_site_id', 'quote_rule_set', ['site_id'])

    op.create_table(
        'quote',
        *_audit_columns(),
        sa.Column('site_code', sa.String(32), nullable=False),
        sa.Column('status', sa.String(24), nullable=False, server_default='draft'),
        sa.Column('member_tier', sa.String(32), nullable=False),
        sa.Column('contract_months', sa.Integer(), nullable=False),
        sa.Column('lines', JSONB, nullable=False),
        sa.Column('request_payload', JSONB, nullable=False),
        sa.Column('ignored_amount_fields', JSONB, nullable=False),
        sa.Column('rule_set_id', sa.Uuid(), nullable=False),
        sa.Column('rule_version', sa.Integer(), nullable=False),
        sa.Column('total_fen', sa.BigInteger(), nullable=False),
        sa.Column('currency', sa.String(8), nullable=False, server_default='CNY'),
        sa.Column('calc_trace', JSONB, nullable=False),
        sa.Column('valid_until', sa.DateTime(timezone=True), nullable=False),
        sa.Column('quote_no', sa.String(32), nullable=True),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('decided_by', sa.String(64), nullable=True),
        sa.Column('reject_reason', sa.String(512), nullable=True),
        sa.Column('void_reason', sa.String(512), nullable=True),
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expired_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('quote_no', name='uq_quote_quote_no'),
    )
    op.create_index('ix_quote_org_id', 'quote', ['org_id'])
    op.create_index('ix_quote_site_id', 'quote', ['site_id'])
    op.create_index('ix_quote_site_status', 'quote', ['site_id', 'status'])
    op.create_index('ix_quote_valid_until', 'quote', ['status', 'valid_until'])

    op.create_table(
        'quote_event',
        *_audit_columns(),
        sa.Column('quote_id', sa.Uuid(), nullable=False),
        sa.Column('action', sa.String(32), nullable=False),
        sa.Column('actor_id', sa.String(64), nullable=False),
        sa.Column('detail', JSONB, nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_quote_event_quote_id', 'quote_event', ['quote_id'])
    op.create_index('ix_quote_event_org_id', 'quote_event', ['org_id'])
    op.create_index('ix_quote_event_site_id', 'quote_event', ['site_id'])


def downgrade() -> None:
    op.drop_table('quote_event')
    op.drop_table('quote')
    op.drop_table('quote_rule_set')

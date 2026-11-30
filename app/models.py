"""报价单相关数据模型。

业务表统一含 id(UUID)/org_id/site_id/created_at/created_by/updated_at/deleted_at(软删除)。
金额一律以「分」存整数。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# UUID 列在 PostgreSQL 上用原生 uuid，其他方言（含测试用 SQLite）退化为 36 位十六进制字符串。
UUID_TYPE = sa.Uuid().with_variant(postgresql.UUID(as_uuid=False), 'postgresql')

JSONB = sa.JSON().with_variant(postgresql.JSONB, 'postgresql')


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AuditMixin:
    '''统一业务字段。'''

    id: Mapped[uuid.UUID] = mapped_column(UUID_TYPE, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[str] = mapped_column(sa.String(36), nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(sa.String(36), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    created_by: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)


class QuoteRuleSet(Base, AuditMixin):
    '''已发布规则表（DOC-031 引擎的规则来源）。'''

    __tablename__ = 'quote_rule_set'

    version: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    status: Mapped[str] = mapped_column(sa.String(16), nullable=False, default='draft')
    member_rates: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    line_rates: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    contract_discounts: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    published_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)

    __table_args__ = (
        sa.UniqueConstraint('site_id', 'version', name='uq_quote_rule_set_site_version'),
    )


class Quote(Base, AuditMixin):
    '''报价单。'''

    __tablename__ = 'quote'

    site_code: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    status: Mapped[str] = mapped_column(sa.String(24), nullable=False, default='draft')
    member_tier: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    contract_months: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    lines: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    request_payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    ignored_amount_fields: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    rule_set_id: Mapped[uuid.UUID] = mapped_column(UUID_TYPE, nullable=False)
    rule_version: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    total_fen: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(sa.String(8), nullable=False, default='CNY')
    calc_trace: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    valid_until: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    quote_no: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(sa.String(512), nullable=True)
    void_reason: Mapped[str | None] = mapped_column(sa.String(512), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    expired_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)

    __table_args__ = (
        sa.UniqueConstraint('quote_no', name='uq_quote_quote_no'),
        sa.Index('ix_quote_site_status', 'site_id', 'status'),
        sa.Index('ix_quote_valid_until', 'status', 'valid_until'),
    )


class QuoteNumberCounter(Base):
    '''正式编号计数表：按 site + 年月递增，行锁保证并发不重号。'''

    __tablename__ = 'quote_number_counter'

    site_id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    period: Mapped[str] = mapped_column(sa.String(6), primary_key=True)
    last_seq: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)


class QuoteEvent(Base, AuditMixin):
    '''报价单操作留痕。'''

    __tablename__ = 'quote_event'

    quote_id: Mapped[uuid.UUID] = mapped_column(UUID_TYPE, nullable=False, index=True)
    action: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    actor_id: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

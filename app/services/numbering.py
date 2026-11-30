"""正式编号生成。

规则：Q-{site_code}-{yyyyMM}-{4 位流水}，按 site 与月份递增。
并发安全靠 PostgreSQL 的计数表行锁（SELECT ... FOR UPDATE）实现：
同一 site+月份内，审批请求逐个拿到行锁、读出当前值、自增、写回，
因此流水号既不重复也不跳号。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import QuoteNumberCounter


def ensure_counter_row(session: Session, site_id: str, period: str, now: datetime) -> None:
    """确保计数行存在。

    PostgreSQL 用 ON CONFLICT DO NOTHING；其他方言退回「插入后冲突则回滚这一条」。
    两种写法都依赖主键 (site_id, period) 的唯一性做并发兜底。
    """
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        stmt = (
            pg_insert(QuoteNumberCounter)
            .values(site_id=site_id, period=period, last_seq=0, updated_at=now)
            .on_conflict_do_nothing(index_elements=["site_id", "period"])
        )
        session.execute(stmt)
        session.flush()
        return

    existing = session.execute(
        select(QuoteNumberCounter.last_seq).where(
            QuoteNumberCounter.site_id == site_id,
            QuoteNumberCounter.period == period,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return
    try:
        session.add(QuoteNumberCounter(site_id=site_id, period=period, last_seq=0, updated_at=now))
        session.flush()
    except IntegrityError:
        session.rollback()
        session.add(QuoteNumberCounter(site_id=site_id, period=period, last_seq=0, updated_at=now))
        session.flush()


def next_sequence(session: Session, site_id: str, period: str, now: datetime) -> int:
    """取下一个流水号。

    PostgreSQL 上这里用 SELECT ... FOR UPDATE 锁住计数行，
    因此并发审批请求拿到的是串行化后的递增序列。
    """
    row = session.execute(
        select(QuoteNumberCounter)
        .where(QuoteNumberCounter.site_id == site_id, QuoteNumberCounter.period == period)
        .with_for_update()
    ).scalar_one()
    seq = int(row.last_seq) + 1
    row.last_seq = seq
    row.updated_at = now
    session.flush()
    return seq


def issue_quote_no(session: Session, site_id: str, site_code: str, now: datetime) -> tuple[str, int]:
    """分配正式编号，返回 (quote_no, seq)。

    锁顺序固定为：先报价单行锁，后计数表行锁，全系统一致，避免死锁。
    """
    period = now.strftime("%Y%m")
    ensure_counter_row(session, site_id, period, now)
    seq = next_sequence(session, site_id, period, now)
    return "Q-%s-%s-%04d" % (site_code, period, seq), seq

"""统一时钟入口。

所有业务时间都从 here 取，测试用 freezegun 冻结 datetime.now，
因此过期定时任务可以在固定时间点上复算。
"""
from __future__ import annotations

from datetime import datetime, timezone


def utcnow() -> datetime:
    """当前 UTC 时间（带时区）。"""
    return datetime.now(timezone.utc)


def period_of(moment: datetime) -> str:
    """编号计数用的周期键，格式 YYYYMM。"""
    return moment.strftime("%Y%m")

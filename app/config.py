"""运行期配置：只从环境变量读取，不把任何连接串写进代码。"""
from __future__ import annotations

import os

DB_URL_ENV = "QUOTE_DATABASE_URL"
REDIS_URL_ENV = "QUOTE_REDIS_URL"

DEFAULT_SITE_CODE = "SITE-A"
DEFAULT_ORG_ID = "org-0001"
DEFAULT_SITE_ID = "site-0001"

# 报价单有效期（天），创建时未显式给出 valid_until 时使用
DEFAULT_VALID_DAYS = 30

# 合同月数允许区间
MIN_CONTRACT_MONTHS = 1
MAX_CONTRACT_MONTHS = 60


def database_url() -> str:
    """返回数据库连接串。

    连接串只能来自环境变量；缺失时直接失败，避免把口令写进代码或日志。
    """
    url = os.environ.get(DB_URL_ENV, "").strip()
    if not url:
        raise RuntimeError(
            "缺少数据库连接串环境变量 " + DB_URL_ENV + "；请在运行环境中设置后再启动服务。"
        )
    return url


def redis_url() -> str | None:
    """可选的缓存连接串；本单不依赖缓存，缺失时返回 None。"""
    return os.environ.get(REDIS_URL_ENV, "").strip() or None


def default_site_code() -> str:
    return os.environ.get("QUOTE_DEFAULT_SITE_CODE", DEFAULT_SITE_CODE).strip() or DEFAULT_SITE_CODE


def default_valid_days() -> int:
    raw = os.environ.get("QUOTE_DEFAULT_VALID_DAYS", "").strip()
    if not raw:
        return DEFAULT_VALID_DAYS
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_VALID_DAYS
    return value if value > 0 else DEFAULT_VALID_DAYS

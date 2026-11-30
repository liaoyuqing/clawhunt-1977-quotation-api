"""数据库引擎与会话管理。"""
from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app import config

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        url = config.database_url()
        options = {'pool_pre_ping': True, 'future': True}
        if url.startswith('sqlite'):
            # SQLite 没有连接池参数，测试与本地快速自检走这一支
            from sqlalchemy.pool import StaticPool

            options['poolclass'] = StaticPool
            options['connect_args'] = {'check_same_thread': False}
        else:
            options['pool_size'] = 20
            options['max_overflow'] = 20
        _engine = create_engine(url, **options)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    return _session_factory


def reset_engine() -> None:
    """测试用：丢弃缓存的引擎与会话工厂。"""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_session() -> Iterator[Session]:
    """FastAPI 依赖：每个请求一个会话，异常时回滚。"""
    session = get_session_factory()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

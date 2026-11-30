"""pytest fixtures.

Dual-track database:
  * when QUOTE_TEST_DATABASE_URL is set, tests run against real PostgreSQL 16
    (the concurrency test REQUIRES real PG because row locks and unique
    constraints are provided by the database, not by the test process);
  * otherwise the suite falls back to an in-memory SQLite database, which is
    a quick smoke run only; concurrency and expiry-job cases are skipped there
    with an explicit reason instead of being faked green.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db import get_session
from app.main import app
from app.models import Base, QuoteRuleSet

TEST_URL_ENV = 'QUOTE_TEST_DATABASE_URL'


def _is_sqlite(url: str) -> bool:
    return url.startswith('sqlite')


@pytest.fixture(scope='session')
def monkeypatch_session():
    '''Session-scoped monkeypatch (the builtin one is function-scoped).'''
    from _pytest.monkeypatch import MonkeyPatch

    mp = MonkeyPatch()
    yield mp
    mp.undo()


@pytest.fixture(scope='session')
def db_url() -> str:
    url = os.environ.get(TEST_URL_ENV, '').strip()
    if url:
        return url
    # SQLite 内存库需要 StaticPool 才能让多线程/多会话看到同一份数据
    return 'sqlite+pysqlite:///file:memdb1977?mode=memory&cache=shared&uri=true'


@pytest.fixture(scope='session')
def engine(db_url: str, monkeypatch_session):
    # the expiry job reads the connection string from the environment;
    # point it at the same test database the fixtures use
    monkeypatch_session.setenv('QUOTE_DATABASE_URL', db_url, prepend=False)


    if _is_sqlite(db_url):
        from sqlalchemy.pool import StaticPool

        eng = create_engine(db_url, future=True, poolclass=StaticPool, connect_args={'check_same_thread': False})
    else:
        eng = create_engine(db_url, future=True, pool_pre_ping=True)
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture(scope='session')
def session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@pytest.fixture(autouse=True)
def clean_tables(engine, db_url):
    '''每个用例前清空业务表，保证用例之间互不干扰。'''
    tables = ['quote_event', 'quote', 'quote_rule_set', 'quote_number_counter']
    with engine.begin() as conn:
        if _is_sqlite(db_url):
            for table in tables:
                conn.execute(text('DELETE FROM ' + table))
        else:
            conn.execute(text('TRUNCATE TABLE quote_event, quote, quote_rule_set, quote_number_counter RESTART IDENTITY CASCADE'))
    yield


@pytest.fixture
def session(session_factory):
    s = session_factory()
    try:
        yield s
    finally:
        s.rollback()
        s.close()


@pytest.fixture
def rule_set(session):
    '''写入一份已发布的规则表（虚构数据）。'''
    now = datetime.now(timezone.utc)
    row = QuoteRuleSet(
        org_id='org-0001',
        site_id='site-0001',
        created_at=now,
        created_by='system:seed',
        updated_at=now,
        version=1,
        status='published',
        member_rates={'standard': 10000, 'premium': 9000, 'flagship': 8500},
        line_rates={
            'space_booth': {'unit_price_fen': 120000, 'unit': 'month'},
            'ad_slot': {'unit_price_fen': 80000, 'unit': 'issue'},
            'workshop': {'unit_price_fen': 350000, 'unit': 'session'},
        },
        contract_discounts={'12': 500, '24': 1000, '36': 1500},
        published_at=now,
    )
    session.add(row)
    session.commit()
    return row


@pytest.fixture
def client(session_factory):
    '''FastAPI 测试客户端，会话依赖指向测试库。'''

    def override_get_session():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def actor(user_id: str, *roles: str, site_id: str = 'site-0001', org_id: str = 'org-0001') -> dict[str, str]:
    '''构造身份请求头（S2-IAM 接口桩）。'''
    return {
        'X-Actor-Id': user_id,
        'X-Actor-Roles': ','.join(roles),
        'X-Site-Id': site_id,
        'X-Org-Id': org_id,
    }


def lines(qty: int = 2) -> list[dict]:
    return [{'code': 'space_booth', 'qty': qty, 'name': 'booth'}]


def context(months: int = 12, tier: str = 'premium') -> dict:
    return {'member_tier': tier, 'contract_months': months}


def unique_site(tag: str) -> str:
    '''生成一次性场地 ID，用于隔离并发用例。'''
    return 'site-' + uuid.uuid4().hex[:12]

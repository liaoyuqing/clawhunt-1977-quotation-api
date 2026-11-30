'''AC1：20 个并发审批请求生成的编号连续且无重复。

并发语义由 PostgreSQL 的行锁 + 唯一约束保证，必须跑真实 PG；
内存 SQLite 不支持行级锁语义，用例在 SQLite 轨上显式跳过，不做假绿。
'''
from __future__ import annotations

import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db import get_session
from app.main import app
from app.models import Base
from tests.conftest import actor, context, lines

CONCURRENCY = 20


def _prepare_pg(url: str, site_id: str) -> None:
    '''在真实 PG 上建表并写入已发布规则表（并发用例自带独立场地）。'''
    eng = create_engine(url, future=True, pool_pre_ping=True)
    Base.metadata.create_all(eng)
    member = {'standard': 10000, 'premium': 9000}
    line_rates = {'space_booth': {'unit_price_fen': 120000}}
    disc = {'12': 500}
    with eng.begin() as conn:
        conn.execute(text('DELETE FROM quote_event'))
        conn.execute(text('DELETE FROM quote'))
        conn.execute(text('DELETE FROM quote_rule_set'))
        conn.execute(text('DELETE FROM quote_number_counter'))
        conn.execute(
            text(
                'INSERT INTO quote_rule_set (id, org_id, site_id, created_at, created_by, updated_at, '
                'version, status, member_rates, line_rates, contract_discounts, published_at) '
                'VALUES (gen_random_uuid(), :org, :site, now(), :who, now(), 1, :status, '
                'CAST(:member AS json), CAST(:rates AS json), CAST(:disc AS json), now())'
            ),
            {
                'org': 'org-0001',
                'site': site_id,
                'who': 'system:seed',
                'status': 'published',
                'member': json.dumps(member),
                'rates': json.dumps(line_rates),
                'disc': json.dumps(disc),
            },
        )
    eng.dispose()


def _make_client(url: str):
    '''每个线程用自己的会话，避免跨线程共享 Session。'''
    eng = create_engine(url, future=True, pool_size=30, max_overflow=30, pool_pre_ping=True)
    factory = sessionmaker(bind=eng, expire_on_commit=False, future=True)

    def override_get_session():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_session] = override_get_session
    return eng, TestClient(app)


@pytest.mark.skipif(
    not os.environ.get('QUOTE_TEST_DATABASE_URL', '').strip(),
    reason='并发编号用例需要真实 PostgreSQL 的行锁语义，SQLite 轨不提供',
)
def test_concurrent_approval_numbers_are_sequential_and_unique():
    url = os.environ['QUOTE_TEST_DATABASE_URL'].strip()
    site_id = 'site-conc-001'
    _prepare_pg(url, site_id)
    eng, client = _make_client(url)

    creator = actor('user-creator', 'doc.quote.write', site_id=site_id)
    approver = actor('user-approver', 'doc.quote.approve', site_id=site_id)

    created: list[str] = []
    for _ in range(CONCURRENCY):
        resp = client.post(
            '/api/doc/quotes',
            json={'lines': lines(1), 'context': context()},
            headers=creator,
        )
        assert resp.status_code == 201, resp.text
        quote_id = resp.json()['id']
        resp = client.post('/api/doc/quotes/%s/submit' % quote_id, headers=creator)
        assert resp.status_code == 200, resp.text
        created.append(quote_id)

    barrier = threading.Barrier(CONCURRENCY)
    results: list[str] = []
    errors: list[str] = []
    lock = threading.Lock()

    def approve(quote_id: str) -> None:
        try:
            barrier.wait(timeout=30)
            resp = client.post('/api/doc/quotes/%s/approve' % quote_id, headers=approver)
            with lock:
                if resp.status_code != 200:
                    errors.append('%s -> HTTP %s %s' % (quote_id, resp.status_code, resp.text))
                else:
                    results.append(resp.json()['quote_no'])
        except Exception as exc:
            with lock:
                errors.append('%s -> %r' % (quote_id, exc))

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        list(pool.map(approve, created))

    app.dependency_overrides.clear()
    eng.dispose()

    assert not errors, '并发审批出现失败：' + ' | '.join(errors)
    assert len(results) == CONCURRENCY, '应产生 %d 个编号，实际 %d 个' % (CONCURRENCY, len(results))
    assert len(set(results)) == CONCURRENCY, '编号出现重复：' + ','.join(sorted(results))

    seqs = sorted(int(re.search(r'-(\d{4})$', no).group(1)) for no in results)
    assert seqs == list(range(1, CONCURRENCY + 1)), '流水号不连续：%s' % seqs

    for no in results:
        assert re.match(r'^Q-SITE-A-\d{6}-\d{4}$', no), '编号格式不符：' + no
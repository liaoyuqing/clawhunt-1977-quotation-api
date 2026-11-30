'''接口主流程：试算、创建、改稿、提交、审批、驳回、标记发出、作废。

这些用例覆盖需求原文第 1~7 条接口语义，并补齐规则版本过期 409 等分支。
'''
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models import Quote, QuoteRuleSet
from tests.conftest import actor, context, lines


def test_preview_does_not_persist(client, rule_set, session):
    '''试算不落库。'''
    user = actor('user-p', 'doc.quote.write')
    resp = client.post('/api/doc/quotes/preview', json={'lines': lines(1), 'context': context()}, headers=user)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # premium 9000bp * 12-month 500bp discount: 120000 -> 108000 -> 102600
    assert body['total_fen'] == 102600, body
    assert body['rule_version'] == 1
    assert body['calc_trace'], 'calc_trace 不应为空'
    assert session.execute(select(Quote)).scalars().all() == []


def test_create_draft_binds_rule_set_and_version(client, rule_set):
    '''创建草稿要绑定当前已发布规则表的 rule_set_id 与 rule_version。'''
    user = actor('user-c', 'doc.quote.write')
    resp = client.post('/api/doc/quotes', json={'lines': lines(1), 'context': context()}, headers=user)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body['status'] == 'draft'
    assert body['rule_version'] == 1
    assert body['rule_set_id'] == str(rule_set.id)
    assert body['quote_no'] is None


def test_update_draft_recalculates(client, rule_set):
    '''改稿后重算，总额随之变化。'''
    user = actor('user-u', 'doc.quote.write')
    resp = client.post('/api/doc/quotes', json={'lines': lines(1), 'context': context()}, headers=user)
    quote_id = resp.json()['id']
    resp = client.put(
        '/api/doc/quotes/%s' % quote_id,
        json={'lines': lines(4), 'context': context()},
        headers=user,
    )
    assert resp.status_code == 200, resp.text
    # 4 * 120000 -> premium 9000bp -> 432000 -> 12-month 500bp -> 410400
    assert resp.json()['total_fen'] == 410400, resp.text


def test_update_non_draft_returns_conflict(client, rule_set):
    '''反向用例：已提交的单子不能再改。'''
    user = actor('user-u2', 'doc.quote.write')
    resp = client.post('/api/doc/quotes', json={'lines': lines(1), 'context': context()}, headers=user)
    quote_id = resp.json()['id']
    client.post('/api/doc/quotes/%s/submit' % quote_id, headers=user)
    resp = client.put('/api/doc/quotes/%s' % quote_id, json={'lines': lines(4), 'context': context()}, headers=user)
    assert resp.status_code == 409, resp.text
    assert resp.json()['code'] == 'quote_not_draft'


def test_submit_with_outdated_rule_returns_409(client, rule_set, session):
    '''规则表发布新版本后提交返回 409 rule_outdated。'''
    user = actor('user-s', 'doc.quote.write')
    resp = client.post('/api/doc/quotes', json={'lines': lines(1), 'context': context()}, headers=user)
    quote_id = resp.json()['id']

    now = datetime.now(timezone.utc)
    session.add(
        QuoteRuleSet(
            org_id='org-0001',
            site_id='site-0001',
            created_at=now,
            created_by='system:seed',
            updated_at=now,
            version=2,
            status='published',
            member_rates=rule_set.member_rates,
            line_rates=rule_set.line_rates,
            contract_discounts=rule_set.contract_discounts,
            published_at=now,
        )
    )
    session.commit()

    resp = client.post('/api/doc/quotes/%s/submit' % quote_id, headers=user)
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body['code'] == 'rule_outdated', body
    assert body['current_rule_version'] == 2
    assert body['quote_rule_version'] == 1


def test_reject_requires_reason(client, rule_set):
    '''驳回原因必填。'''
    user = actor('user-r', 'doc.quote.write')
    resp = client.post('/api/doc/quotes', json={'lines': lines(1), 'context': context()}, headers=user)
    quote_id = resp.json()['id']
    client.post('/api/doc/quotes/%s/submit' % quote_id, headers=user)
    approver = actor('user-r-approver', 'doc.quote.approve')
    resp = client.post('/api/doc/quotes/%s/reject' % quote_id, json={'reason': ''}, headers=approver)
    assert resp.status_code == 422, resp.text


def test_void_requires_reason_and_sets_status(client, rule_set):
    '''作废原因必填，作废后状态为 voided。'''
    user = actor('user-v', 'doc.quote.write')
    resp = client.post('/api/doc/quotes', json={'lines': lines(1), 'context': context()}, headers=user)
    quote_id = resp.json()['id']
    resp = client.post('/api/doc/quotes/%s/void' % quote_id, json={'reason': ''}, headers=user)
    assert resp.status_code == 422, resp.text
    resp = client.post('/api/doc/quotes/%s/void' % quote_id, json={'reason': '客户放弃'}, headers=user)
    assert resp.status_code == 200, resp.text
    assert resp.json()['status'] == 'voided'


def test_mark_sent_requires_approved(client, rule_set):
    '''反向用例：草稿不能直接标记已发出。'''
    user = actor('user-ms', 'doc.quote.write')
    resp = client.post('/api/doc/quotes', json={'lines': lines(1), 'context': context()}, headers=user)
    quote_id = resp.json()['id']
    resp = client.post('/api/doc/quotes/%s/mark-sent' % quote_id, headers=user)
    assert resp.status_code == 409, resp.text
    assert resp.json()['code'] == 'quote_not_approved'


def test_mark_sent_after_approve(client, rule_set):
    '''审批通过后可标记已发出。'''
    user = actor('user-ms2', 'doc.quote.write')
    resp = client.post('/api/doc/quotes', json={'lines': lines(1), 'context': context()}, headers=user)
    quote_id = resp.json()['id']
    client.post('/api/doc/quotes/%s/submit' % quote_id, headers=user)
    approver = actor('user-ms-approver', 'doc.quote.approve')
    resp = client.post('/api/doc/quotes/%s/approve' % quote_id, headers=approver)
    assert resp.status_code == 200, resp.text
    resp = client.post('/api/doc/quotes/%s/mark-sent' % quote_id, headers=user)
    assert resp.status_code == 200, resp.text
    assert resp.json()['status'] == 'sent'


def test_preview_requires_published_rule_set(client, session):
    '''反向用例：没有已发布规则表时报 422。'''
    user = actor('user-nr', 'doc.quote.write')
    resp = client.post('/api/doc/quotes/preview', json={'lines': lines(1), 'context': context()}, headers=user)
    assert resp.status_code == 422, resp.text
    assert resp.json()['code'] == 'no_published_rule_set'


def test_unknown_member_tier_returns_422(client, rule_set):
    '''反向用例：未知会员等级报错。'''
    user = actor('user-ut', 'doc.quote.write')
    resp = client.post(
        '/api/doc/quotes/preview',
        json={'lines': lines(1), 'context': {'member_tier': 'unknown-tier', 'contract_months': 12}},
        headers=user,
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()['code'] == 'member_tier_unknown'


def test_valid_until_must_be_future(client, rule_set):
    '''有效期必须晚于当前时间。'''
    user = actor('user-vu', 'doc.quote.write')
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    resp = client.post(
        '/api/doc/quotes',
        json={'lines': lines(1), 'context': context(), 'valid_until': past},
        headers=user,
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()['code'] == 'valid_until_invalid'


def test_openapi_schema_exposes_all_endpoints(client, rule_set):
    '''OpenAPI 描述覆盖需求里的 8 个接口。'''
    schema = client.get('/openapi.json').json()
    paths = schema['paths']
    for path in [
        '/api/doc/quotes/preview',
        '/api/doc/quotes',
        '/api/doc/quotes/{quote_id}',
        '/api/doc/quotes/{quote_id}/submit',
        '/api/doc/quotes/{quote_id}/approve',
        '/api/doc/quotes/{quote_id}/reject',
        '/api/doc/quotes/{quote_id}/mark-sent',
        '/api/doc/quotes/{quote_id}/void',
    ]:
        assert path in paths, 'OpenAPI 缺少路径：' + path
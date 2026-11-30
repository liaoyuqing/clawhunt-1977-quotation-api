'''AC2：创建人审批自己的报价单返回 403。

同一条覆盖 approve 与 reject 两条路径，并补反向用例：有权限的他人审批通过、
无审批权限的用户被拒、重复审批被状态机拒绝。
'''
from __future__ import annotations

import pytest

from tests.conftest import actor, context, lines


@pytest.fixture
def draft_id(client, rule_set):
    creator = actor('user-owner', 'doc.quote.write', 'doc.quote.approve')
    resp = client.post(
        '/api/doc/quotes',
        json={'lines': lines(2), 'context': context()},
        headers=creator,
    )
    assert resp.status_code == 201, resp.text
    quote_id = resp.json()['id']
    resp = client.post('/api/doc/quotes/%s/submit' % quote_id, headers=creator)
    assert resp.status_code == 200, resp.text
    return quote_id


def test_creator_cannot_approve_own_quote(client, draft_id):
    '''创建人即使带审批权限，审批自己的报价单也必须 403。'''
    creator = actor('user-owner', 'doc.quote.write', 'doc.quote.approve')
    resp = client.post('/api/doc/quotes/%s/approve' % draft_id, headers=creator)
    assert resp.status_code == 403, resp.text
    assert resp.json()['code'] == 'self_approval_forbidden', resp.text


def test_creator_cannot_reject_own_quote(client, draft_id):
    '''驳回同样禁止自审。'''
    creator = actor('user-owner', 'doc.quote.write', 'doc.quote.approve')
    resp = client.post(
        '/api/doc/quotes/%s/reject' % draft_id,
        json={'reason': '自审驳回测试'},
        headers=creator,
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()['code'] == 'self_approval_forbidden', resp.text


def test_creator_cannot_approve_own_quote_without_approve_permission(client, draft_id):
    '''创建人没有审批权限时同样是 403（权限缺失优先返回）。'''
    creator = actor('user-owner', 'doc.quote.write')
    resp = client.post('/api/doc/quotes/%s/approve' % draft_id, headers=creator)
    assert resp.status_code == 403, resp.text


def test_other_approver_can_approve(client, draft_id):
    '''反向用例：他人审批应当成功并生成正式编号。'''
    approver = actor('user-approver', 'doc.quote.approve')
    resp = client.post('/api/doc/quotes/%s/approve' % draft_id, headers=approver)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body['status'] == 'approved'
    assert body['quote_no'] and body['quote_no'].startswith('Q-')


def test_approve_twice_returns_conflict(client, draft_id):
    '''反向用例：已审批的单子不能重复审批。'''
    approver = actor('user-approver', 'doc.quote.approve')
    resp = client.post('/api/doc/quotes/%s/approve' % draft_id, headers=approver)
    assert resp.status_code == 200, resp.text
    resp = client.post('/api/doc/quotes/%s/approve' % draft_id, headers=approver)
    assert resp.status_code == 409, resp.text
    assert resp.json()['code'] == 'quote_not_pending', resp.text


def test_missing_roles_header_is_unauthenticated(client, rule_set):
    '''反向用例：网关没有写入角色头时不能凭缺省身份获得任何权限，直接 401。'''
    no_roles = {
        'X-Actor-Id': 'user-anon',
        'X-Site-Id': 'site-0001',
        'X-Org-Id': 'org-0001',
    }
    resp = client.post(
        '/api/doc/quotes',
        json={'lines': lines(1), 'context': context()},
        headers=no_roles,
    )
    assert resp.status_code == 401, resp.text
    assert resp.json()['code'] == 'unauthenticated', resp.text


def test_missing_actor_id_header_is_unauthenticated(client, rule_set):
    '''反向用例：缺操作人 ID 同样 401，不会被降级成任何一个开发默认账号。'''
    no_actor = {
        'X-Actor-Roles': 'doc.quote.write,doc.quote.approve',
        'X-Site-Id': 'site-0001',
        'X-Org-Id': 'org-0001',
    }
    resp = client.post(
        '/api/doc/quotes/preview',
        json={'lines': lines(1), 'context': context()},
        headers=no_actor,
    )
    assert resp.status_code == 401, resp.text
    assert resp.json()['code'] == 'unauthenticated', resp.text


def test_creator_without_roles_cannot_approve_via_defaults(client, draft_id):
    '''反向用例：创建人省略角色头，不能借缺省角色通过自审（401 而非 403 自审）。'''
    bare = {'X-Actor-Id': 'user-owner', 'X-Site-Id': 'site-0001', 'X-Org-Id': 'org-0001'}
    resp = client.post('/api/doc/quotes/%s/approve' % draft_id, headers=bare)
    assert resp.status_code == 401, resp.text

def test_creator_cannot_submit_other_draft(client, rule_set):
    '''反向用例：非创建人不能提交别人的草稿。'''
    owner = actor('user-owner-2', 'doc.quote.write')
    resp = client.post(
        '/api/doc/quotes',
        json={'lines': lines(1), 'context': context()},
        headers=owner,
    )
    assert resp.status_code == 201, resp.text
    quote_id = resp.json()['id']
    other = actor('user-other', 'doc.quote.write')
    resp = client.post('/api/doc/quotes/%s/submit' % quote_id, headers=other)
    assert resp.status_code == 403, resp.text
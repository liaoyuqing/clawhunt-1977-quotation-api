'''AC4: expiry job marks overdue approved / sent quotes as expired.

Time is frozen with freezegun so the job runs at a fixed instant and the
result is recomputable. Quotes are created BEFORE freezing, because freezegun
patches datetime and pydantic 2.9 refuses to build a schema for the patched
datetime under the freeze.
'''
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from freezegun import freeze_time

from app.jobs import expire_quotes
from app.models import Quote
from app.services import quotes as quote_service
from tests.conftest import actor, context, lines


import uuid


def _as_uuid(value):
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _create(client, headers, valid_until: datetime) -> str:
    resp = client.post(
        '/api/doc/quotes',
        json={'lines': lines(1), 'context': context(), 'valid_until': valid_until.isoformat()},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()['id']


def test_expire_job_marks_overdue_approved_and_sent(client, rule_set, session_factory):
    '''Expired: approved & sent past valid_until become expired; draft untouched.'''
    user = actor('user-expire', 'doc.quote.write')
    approver = actor('user-approver-2', 'doc.quote.approve')

    valid_until = datetime.now(timezone.utc) + timedelta(days=3)
    approved_id = _create(client, user, valid_until)
    assert client.post('/api/doc/quotes/%s/submit' % approved_id, headers=user).status_code == 200
    assert client.post('/api/doc/quotes/%s/approve' % approved_id, headers=approver).status_code == 200

    sent_id = _create(client, user, valid_until)
    assert client.post('/api/doc/quotes/%s/submit' % sent_id, headers=user).status_code == 200
    assert client.post('/api/doc/quotes/%s/approve' % sent_id, headers=approver).status_code == 200
    assert client.post('/api/doc/quotes/%s/mark-sent' % sent_id, headers=user).status_code == 200

    draft_id = _create(client, user, valid_until)

    # 1) before valid_until the job is a no-op (frozen 1 day before)
    with freeze_time(valid_until - timedelta(days=1)):
        report_before = expire_quotes.run_once()
    assert report_before['expired'] == 0, report_before

    # 2) after valid_until the job expires approved + sent, but not draft
    with freeze_time(valid_until + timedelta(days=1)):
        report = expire_quotes.run_once()
    assert report['expired'] == 2, report
    assert report['scanned'] == 2, report

    s = session_factory()
    try:
        approved = s.get(Quote, _as_uuid(approved_id))
        sent = s.get(Quote, _as_uuid(sent_id))
        draft = s.get(Quote, _as_uuid(draft_id))
        assert approved.status == 'expired', approved.status
        assert sent.status == 'expired', sent.status
        assert approved.expired_at is not None
        assert sent.expired_at is not None
        assert draft.status == 'draft', 'draft must not be touched: ' + draft.status
    finally:
        s.close()


def test_expire_job_is_noop_before_valid_until(session, rule_set):
    '''Before valid_until nothing is rewritten.'''
    now = datetime(2026, 3, 10, tzinfo=timezone.utc)
    report = quote_service.expire_overdue_quotes(session, now)
    assert report['expired'] == 0
    assert report['scanned'] == 0


def test_expire_job_only_touches_approved_and_sent(session, rule_set):
    '''Reverse case: pending / rejected / voided / draft are not affected.'''
    now = datetime(2026, 3, 10, tzinfo=timezone.utc)
    past = now - timedelta(days=1)
    statuses = ['pending_approval', 'rejected', 'voided', 'draft']
    ids = []
    for status in statuses:
        q = Quote(
            org_id='org-0001',
            site_id='site-0001',
            created_at=now,
            created_by='user-x',
            updated_at=now,
            site_code='SITE-A',
            status=status,
            member_tier='premium',
            contract_months=12,
            lines=[],
            request_payload={},
            ignored_amount_fields=[],
            rule_set_id=rule_set.id,
            rule_version=1,
            total_fen=1,
            calc_trace=[],
            valid_until=past,
        )
        session.add(q)
        session.flush()
        ids.append(q.id)
    session.commit()

    report = quote_service.expire_overdue_quotes(session, now)
    session.commit()
    assert report['expired'] == 0, report
    for qid in ids:
        assert session.get(Quote, qid).status in statuses

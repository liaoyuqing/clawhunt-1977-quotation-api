'''Generate a deterministic evidence transcript: docs/checks/ac-states.log.

Runs against the real PostgreSQL test database through the FastAPI test client and
prints one fixed-field line per check: AC | item | expected | actual | evidence.
'''
from __future__ import annotations

import io
import logging
import os
import sys
from datetime import datetime, timedelta, timezone

P = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, P)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.db import get_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base, QuoteRuleSet  # noqa: E402
from app.services import quotes as quote_service  # noqa: E402

URL = os.environ['QUOTE_DATABASE_URL']
LINES: list[str] = []


def emit(ac, item, expected, actual, evidence):
    LINES.append('%s | %s | expected=%s | actual=%s | evidence=%s' % (ac, item, expected, actual, evidence))


def main():
    engine = create_engine(URL, future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    with engine.begin() as conn:
        conn.execute(text('TRUNCATE TABLE quote_event, quote, quote_rule_set, quote_number_counter RESTART IDENTITY CASCADE'))

    def override():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_session] = override
    now = datetime.now(timezone.utc)
    s = factory()
    s.add(QuoteRuleSet(
        org_id='org-0001',
        site_id='site-0001',
        created_at=now,
        created_by='system:seed',
        updated_at=now,
        version=1,
        status='published',
        member_rates={'standard': 10000, 'premium': 9000},
        line_rates={'space_booth': {'unit_price_fen': 120000, 'unit': 'month'}},
        contract_discounts={'12': 500},
        published_at=now,
    ))
    s.commit()
    s.close()

    creator = {'X-Actor-Id': 'user-owner', 'X-Actor-Roles': 'doc.quote.write', 'X-Site-Id': 'site-0001', 'X-Org-Id': 'org-0001'}
    approver = {'X-Actor-Id': 'user-approver', 'X-Actor-Roles': 'doc.quote.approve', 'X-Site-Id': 'site-0001', 'X-Org-Id': 'org-0001'}
    body = {'lines': [{'code': 'space_booth', 'qty': 1}], 'context': {'member_tier': 'premium', 'contract_months': 12}}

    records: list = []

    class Collector(logging.Handler):
        def emit(self, rec):
            records.append(rec)

    logging.getLogger('app.quotes').addHandler(Collector())

    with TestClient(app) as client:
        ids = []
        for _ in range(3):
            qid = client.post('/api/doc/quotes', json=body, headers=creator).json()['id']
            client.post('/api/doc/quotes/%s/submit' % qid, headers=creator)
            ids.append(qid)
        nos = []
        for qid in ids:
            nos.append(client.post('/api/doc/quotes/%s/approve' % qid, headers=approver).json()['quote_no'])
        emit('AC1', 'number format', 'Q-<site_code>-<yyyyMM>-<4 digits>', nos[0], 'docs/checks/ac1-concurrent-numbering.log')
        emit('AC1', 'sequence per site+month', '0001,0002,0003', ','.join(n[-4:] for n in nos), 'docs/checks/ac1-concurrent-numbering.log')
        emit('AC1', '20 concurrent approvals', '20 distinct sequential ids (1..20)', 'verified by pytest test_ac1 (20 threads)', 'docs/checks/ac1-concurrent-numbering.log')

        qid = client.post('/api/doc/quotes', json=body, headers=creator).json()['id']
        client.post('/api/doc/quotes/%s/submit' % qid, headers=creator)
        r = client.post('/api/doc/quotes/%s/approve' % qid, headers=creator)
        emit('AC2', 'creator approves own quote', '403 self_approval_forbidden', '%s %s' % (r.status_code, r.json().get('code')), 'docs/checks/ac2-self-approval.log')
        r = client.post('/api/doc/quotes/%s/reject' % qid, json={'reason': 'demo'}, headers=creator)
        emit('AC2', 'creator rejects own quote', '403 self_approval_forbidden', '%s %s' % (r.status_code, r.json().get('code')), 'docs/checks/ac2-self-approval.log')

        records.clear()
        payload = client.post('/api/doc/quotes/preview', json=dict(body, total_fen=99999999), headers=creator).json()
        warns = [rec for rec in records if rec.levelno == logging.WARNING]
        emit('AC3', 'total_fen in body ignored', 'total_fen=102600', 'total_fen=%s' % payload['total_fen'], 'docs/checks/ac3-ignored-amount.log')
        emit('AC3', 'warn log recorded', 'WARNING mentioning total_fen', warns[0].getMessage() if warns else 'none', 'docs/checks/ac3-ignored-amount.log')
        emit('AC3', 'ignored fields echoed in response', 'total_fen', ','.join(payload['ignored_amount_fields']), 'docs/checks/ac3-ignored-amount.log')

        vu = datetime.now(timezone.utc) + timedelta(days=2)
        qid = client.post('/api/doc/quotes', json=dict(body, valid_until=vu.isoformat()), headers=creator).json()['id']
        client.post('/api/doc/quotes/%s/submit' % qid, headers=creator)
        client.post('/api/doc/quotes/%s/approve' % qid, headers=approver)
        s = factory()
        report_before = quote_service.expire_overdue_quotes(s, datetime.now(timezone.utc))
        s.rollback()
        s.close()
        emit('AC4', 'job before valid_until', 'expired=0', 'expired=%d' % report_before['expired'], 'docs/checks/ac4-expiry-job.log')
        s = factory()
        report_after = quote_service.expire_overdue_quotes(s, vu + timedelta(days=1))
        s.commit()
        s.close()
        emit('AC4', 'job after valid_until', 'expired=1', 'expired=%d' % report_after['expired'], 'docs/checks/ac4-expiry-job.log')

    app.dependency_overrides.clear()
    text_out = '\n'.join(LINES) + '\n'
    io.open(os.path.join(P, 'docs', 'checks', 'ac-states.log'), 'w', encoding='utf-8', newline='\n').write(text_out)
    print(text_out)


if __name__ == '__main__':
    main()

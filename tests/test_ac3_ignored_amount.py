'''AC3：请求体携带 total_fen 时结果仍等于引擎计算值，且记录 warn 日志。

断言方式：caplog 捕获 logger app.quotes 的 WARNING 记录，检查其中列出了被忽略的
金额字段；同时比对响应金额与引擎独立计算值一致。
'''
from __future__ import annotations

import logging

import pytest

from app.engine import pricing
from app.services import quotes as quote_service
from tests.conftest import actor, context, lines


def test_total_fen_in_body_is_ignored_and_warn_logged(client, rule_set, caplog):
    '''请求体带 total_fen，结果仍等于引擎计算值，并记录 warn 日志。'''
    user = actor('user-amount', 'doc.quote.write')
    payload = {
        'lines': lines(3),
        'context': context(months=24),
        'total_fen': 99999999,
    }
    with caplog.at_level(logging.WARNING, logger='app.quotes'):
        resp = client.post('/api/doc/quotes/preview', json=payload, headers=user)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # 独立按规则表算一次期望值：3 * 120000 = 360000，premium 9000bp -> 324000，24 月打 1000bp -> 291600
    expected, _trace = pricing.calculate(
        pricing.to_rule_set(rule_set),
        lines(3),
        'premium',
        24,
    )
    assert expected == 291600, '引擎计算值与预期不符：%s' % expected
    assert body['total_fen'] == expected, '结果未以引擎计算值为准：%s' % body
    assert body['total_fen'] != 99999999
    assert 'total_fen' in body['ignored_amount_fields']

    warnings = [rec for rec in caplog.records if rec.levelno == logging.WARNING and rec.name == 'app.quotes']
    assert warnings, '未记录 warn 日志'
    assert any('total_fen' in rec.getMessage() for rec in warnings), [rec.getMessage() for rec in warnings]
    assert any('忽略' in rec.getMessage() for rec in warnings), [rec.getMessage() for rec in warnings]


def test_amount_field_inside_line_is_ignored(client, rule_set, caplog):
    '''明细行里夹带的金额字段同样被忽略并记 warn。'''
    user = actor('user-amount-2', 'doc.quote.write')
    payload = {
        'lines': [{'code': 'space_booth', 'qty': 2, 'unit_price_fen': 1, 'price': 2}],
        'context': context(),
    }
    with caplog.at_level(logging.WARNING, logger='app.quotes'):
        resp = client.post('/api/doc/quotes/preview', json=payload, headers=user)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    expected, _ = pricing.calculate(pricing.to_rule_set(rule_set), [{'code': 'space_booth', 'qty': 2}], 'premium', 12)
    assert body['total_fen'] == expected
    assert body['total_fen'] != 2
    ignored = body['ignored_amount_fields']
    assert 'lines[0].unit_price_fen' in ignored, ignored
    assert 'lines[0].price' in ignored, ignored
    warnings = [rec for rec in caplog.records if rec.levelno == logging.WARNING and rec.name == 'app.quotes']
    assert any('unit_price_fen' in rec.getMessage() for rec in warnings), [rec.getMessage() for rec in warnings]


def test_create_draft_ignores_body_total_fen(client, rule_set, caplog):
    '''落库路径同样以引擎值为准，并把忽略字段记录在报价单上。'''
    user = actor('user-amount-3', 'doc.quote.write')
    with caplog.at_level(logging.WARNING, logger='app.quotes'):
        resp = client.post(
            '/api/doc/quotes',
            json={'lines': lines(1), 'context': context(), 'total_fen': 42424242},
            headers=user,
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body['total_fen'] != 42424242
    # one space_booth at 120000 -> premium 9000bp = 108000 -> 12-month 500bp = 102600
    assert body['total_fen'] == 102600, body['total_fen']
    assert 'total_fen' in body['ignored_amount_fields']
    warnings = [rec for rec in caplog.records if rec.levelno == logging.WARNING and rec.name == 'app.quotes']
    assert warnings, '未记录 warn 日志'


def test_amount_field_name_detection_unit():
    '''反向用例：不含金额的字段不会被误报。'''
    raw = {'lines': [{'code': 'x', 'qty': 1, 'name': '展位'}], 'context': {'member_tier': 'a', 'contract_months': 1}}
    assert quote_service.find_ignored_amount_fields(raw) == []
    raw2 = {'lines': [{'code': 'x', 'qty': 1}], 'total_fen': 1, 'extra_amount': 2}
    found = quote_service.find_ignored_amount_fields(raw2)
    assert 'total_fen' in found
    assert 'extra_amount' not in found
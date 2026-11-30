'''报价计算引擎。

本单依赖 S5-DOC-031 的报价引擎，接口尚未联调，因此这里实现一个确定性的规则表引擎，
输入输出契约与 DOC-031 对齐：输入 lines 与 context，输出金额（分）与 calc_trace。
对接真实引擎时只需替换 calculate() 的实现，调用方契约不变。
'''
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.models import QuoteRuleSet

# 规则表里的费率一律用基点（bp）表示：10000bp = 100%
BPS = 10_000


@dataclass(frozen=True)
class PricingRuleSet:
    '''引擎可用的规则快照。'''

    rule_set_id: str
    version: int
    member_rates: dict[str, int]
    line_rates: dict[str, dict[str, int]]
    contract_discounts: dict[str, int]


def round_bp(amount: int, bp: int) -> int:
    '''按基点缩放，四舍五入到分（半值进位）。

    全程整数运算，避免浮点误差导致金额不可复算。
    '''
    return (amount * bp + BPS // 2) // BPS


def to_rule_set(row: QuoteRuleSet) -> PricingRuleSet:
    '''把规则表行转成引擎快照。'''
    member: dict[str, int] = {}
    for key, value in (row.member_rates or {}).items():
        member[str(key)] = int(value)
    rates: dict[str, dict[str, int]] = {}
    for key, row_value in (row.line_rates or {}).items():
        fields: dict[str, int] = {}
        for field_key, field_value in (row_value or {}).items():
            if isinstance(field_value, bool) or not isinstance(field_value, (int, float)):
                continue
            fields[str(field_key)] = int(field_value)
        rates[str(key)] = fields
    discounts: dict[str, int] = {}
    for key, value in (row.contract_discounts or {}).items():
        discounts[str(key)] = int(value)
    return PricingRuleSet(
        rule_set_id=str(row.id),
        version=row.version,
        member_rates=member,
        line_rates=rates,
        contract_discounts=discounts,
    )


def load_published_rule_set(session: Session, site_id: str) -> PricingRuleSet:
    '''读取该场地当前已发布的规则表；没有已发布版本时报错。'''
    row = session.execute(
        select(QuoteRuleSet)
        .where(QuoteRuleSet.site_id == site_id, QuoteRuleSet.status == 'published')
        .order_by(QuoteRuleSet.version.desc())
        .limit(1)
    ).scalar_one_or_none()
    if row is None:
        raise AppError(422, 'no_published_rule_set', '该场地没有已发布的规则表，无法计算报价。')
    return to_rule_set(row)


def calculate(
    rule_set: PricingRuleSet,
    lines: list[dict[str, Any]],
    member_tier: str,
    contract_months: int,
) -> tuple[int, list[dict[str, Any]]]:
    '''按规则表计算报价总额，返回 (total_fen, calc_trace)。

    金额只由本函数决定，调用方传入的任何金额字段都不会进入计算。
    '''
    if not lines:
        raise AppError(422, 'empty_lines', '报价单至少需要一条明细行。')

    trace: list[dict[str, Any]] = []
    subtotal = 0
    for index, line in enumerate(lines):
        code = str(line.get('code') or '').strip()
        qty = int(line.get('qty') or 0)
        if not code:
            raise AppError(422, 'line_code_required', '第 %d 条明细缺少 code。' % (index + 1))
        if qty <= 0:
            raise AppError(422, 'line_qty_invalid', '第 %d 条明细的 qty 必须为正整数。' % (index + 1))
        rate = rule_set.line_rates.get(code)
        if rate is None or 'unit_price_fen' not in rate:
            raise AppError(422, 'line_rate_missing', '规则表 v%d 没有明细 %s 的单价。' % (rule_set.version, code))
        unit_price_fen = int(rate['unit_price_fen'])
        line_total = unit_price_fen * qty
        subtotal += line_total
        trace.append(
            {
                'step': 'line',
                'index': index,
                'code': code,
                'qty': qty,
                'unit_price_fen': unit_price_fen,
                'line_total_fen': line_total,
            }
        )

    member_rate_bp = rule_set.member_rates.get(member_tier)
    if member_rate_bp is None:
        raise AppError(422, 'member_tier_unknown', '规则表 v%d 没有会员等级 %s 的费率。' % (rule_set.version, member_tier))
    after_member = round_bp(subtotal, member_rate_bp)
    trace.append(
        {
            'step': 'member_tier',
            'member_tier': member_tier,
            'rate_bp': member_rate_bp,
            'amount_fen': after_member,
        }
    )

    discount_bp = int(rule_set.contract_discounts.get(str(contract_months), 0))
    total = round_bp(after_member, BPS - discount_bp)
    trace.append(
        {
            'step': 'contract_months',
            'contract_months': contract_months,
            'discount_bp': discount_bp,
            'amount_fen': total,
        }
    )
    trace.append({'step': 'total', 'amount_fen': total, 'rule_version': rule_set.version})
    return total, trace

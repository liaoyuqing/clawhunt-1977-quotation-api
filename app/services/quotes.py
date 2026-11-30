"""报价单业务服务。

关键约束：
* 金额只由引擎（app.engine.pricing.calculate）计算，请求体里的任何金额字段都被忽略并记 warn 日志；
* 正式编号在审批通过时按 site + 年月递增，用计数表行锁保证并发不重号；
* 只有 draft 能改，只有审批人能审批，且审批人不能是创建人。
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config
from app.clock import utcnow
from app.engine import pricing
from app.errors import AppError
from app.iam import PERM_APPROVE, Principal, require
from app.models import Quote, QuoteEvent, QuoteRuleSet
from app.services import numbering

logger = logging.getLogger("app.quotes")

# 请求体里被视为「金额」的字段名；出现即忽略并记 warn
AMOUNT_FIELD_NAMES = {
    "total_fen",
    "subtotal_fen",
    "amount_fen",
    "unit_price_fen",
    "price_fen",
    "discount_fen",
    "tax_fen",
    "total",
    "amount",
    "price",
    "subtotal",
    "total_amount",
    "total_price",
    "discount",
    "tax",
}

STATUS_DRAFT = "draft"
STATUS_PENDING = "pending_approval"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_SENT = "sent"
STATUS_VOIDED = "voided"
STATUS_EXPIRED = "expired"


def _norm(value: Any) -> str:
    return str(value or "").strip().lower()


def find_ignored_amount_fields(raw: Any, path: str = "") -> list[str]:
    """递归找出请求体里的金额字段，返回字段路径列表。"""
    found: list[str] = []
    if isinstance(raw, dict):
        for key, value in raw.items():
            child = "%s.%s" % (path, key) if path else str(key)
            if _norm(key) in AMOUNT_FIELD_NAMES:
                found.append(child)
            else:
                found.extend(find_ignored_amount_fields(value, child))
    elif isinstance(raw, list):
        for index, value in enumerate(raw):
            found.extend(find_ignored_amount_fields(value, "%s[%d]" % (path, index)))
    return found


def warn_ignored_amounts(ignored: list[str], quote_id: str | None = None) -> None:
    """记录金额字段被忽略的 warn 日志。"""
    if not ignored:
        return
    logger.warning(
        "请求体携带金额字段，已忽略并以引擎计算值为准：fields=%s quote_id=%s",
        ",".join(sorted(ignored)),
        quote_id or "-",
    )


def _uuid_of(value):
    '''把规则表 ID（字符串或 UUID）归一为 UUID，避免写库时类型不一致。'''
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _effective_valid_until(valid_until: datetime | None, created_at: datetime) -> datetime:
    if valid_until is None:
        return created_at + timedelta(days=config.default_valid_days())
    if valid_until.tzinfo is None:
        valid_until = valid_until.replace(tzinfo=timezone.utc)
    if valid_until <= created_at:
        raise AppError(422, "valid_until_invalid", "有效期截止时间必须晚于当前时间。")
    return valid_until


def _as_uuid(value):
    '''把路径参数转成 UUID；非法 UUID 视为不存在。'''
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _load_quote(session: Session, quote_id: str) -> Quote:
    quote = session.get(Quote, _as_uuid(quote_id))
    if quote is None or quote.deleted_at is not None:
        raise AppError(404, "quote_not_found", "报价单不存在。")
    return quote


def _site_code_of(quote: Quote) -> str:
    return quote.site_code or config.default_site_code()


def to_dict(quote: Quote) -> dict[str, Any]:
    """把模型转成响应字典。"""
    return {
        "id": str(quote.id),
        "status": quote.status,
        "site_code": quote.site_code,
        "member_tier": quote.member_tier,
        "contract_months": quote.contract_months,
        "total_fen": int(quote.total_fen),
        "currency": quote.currency,
        "rule_set_id": str(quote.rule_set_id),
        "rule_version": int(quote.rule_version),
        "valid_until": quote.valid_until,
        "quote_no": quote.quote_no,
        "created_by": quote.created_by,
        "ignored_amount_fields": list(quote.ignored_amount_fields or []),
        "calc_trace": list(quote.calc_trace or []),
        "reject_reason": quote.reject_reason,
        "void_reason": quote.void_reason,
        "created_at": quote.created_at,
        "updated_at": quote.updated_at,
    }


def _log_event(session: Session, quote: Quote, action: str, actor_id: str, detail: dict[str, Any] | None = None) -> None:
    session.add(
        QuoteEvent(
            quote_id=quote.id,
            org_id=quote.org_id,
            site_id=quote.site_id,
            action=action,
            actor_id=actor_id,
            detail=detail or {},
            created_at=utcnow(),
            created_by=actor_id,
            updated_at=utcnow(),
        )
    )


def preview(session: Session, principal: Principal, lines: list[dict[str, Any]], member_tier: str, contract_months: int, raw: dict[str, Any] | None = None) -> dict[str, Any]:
    """试算：不落库。

    返回 total_fen 与 calc_trace。请求体里的金额字段被忽略并记 warn。
    """
    ignored = find_ignored_amount_fields(raw or {})
    warn_ignored_amounts(ignored)
    rule_set = pricing.load_published_rule_set(session, principal.site_id)
    total, trace = pricing.calculate(rule_set, lines, member_tier, contract_months)
    return {
        "total_fen": total,
        "currency": "CNY",
        "rule_set_id": rule_set.rule_set_id,
        "rule_version": rule_set.version,
        "calc_trace": trace,
        "ignored_amount_fields": ignored,
    }


def create_draft(session: Session, principal: Principal, lines: list[dict[str, Any]], member_tier: str, contract_months: int, raw: dict[str, Any] | None = None, valid_until: datetime | None = None, site_code: str | None = None) -> Quote:
    """创建草稿：保存输入与计算结果，绑定当前已发布规则表的 rule_set_id 与 rule_version。"""
    require(principal, "doc.quote.write")
    ignored = find_ignored_amount_fields(raw or {})
    warn_ignored_amounts(ignored)
    rule_set = pricing.load_published_rule_set(session, principal.site_id)
    total, trace = pricing.calculate(rule_set, lines, member_tier, contract_months)
    now = utcnow()
    quote = Quote(
        org_id=principal.org_id,
        site_id=principal.site_id,
        created_at=now,
        created_by=principal.user_id,
        updated_at=now,
        site_code=(site_code or config.default_site_code()),
        status=STATUS_DRAFT,
        member_tier=member_tier,
        contract_months=contract_months,
        lines=[dict(line) for line in lines],
        request_payload={"lines": [dict(line) for line in lines], "context": {"member_tier": member_tier, "contract_months": contract_months}},
        ignored_amount_fields=ignored,
        rule_set_id=_uuid_of(rule_set.rule_set_id),
        rule_version=rule_set.version,
        total_fen=total,
        currency="CNY",
        calc_trace=trace,
        valid_until=_effective_valid_until(valid_until, now),
    )
    session.add(quote)
    session.flush()
    _log_event(session, quote, "create", principal.user_id, {"total_fen": total, "rule_version": rule_set.version})
    return quote


def update_draft(session: Session, principal: Principal, quote_id: str, lines: list[dict[str, Any]], member_tier: str, contract_months: int, raw: dict[str, Any] | None = None, valid_until: datetime | None = None) -> Quote:
    """修改草稿：仅 draft 可改，改完按当前规则重算。"""
    require(principal, "doc.quote.write")
    quote = _load_quote(session, quote_id)
    if quote.status != STATUS_DRAFT:
        raise AppError(409, "quote_not_draft", "只有草稿可以修改，当前状态：" + quote.status)
    if quote.created_by != principal.user_id:
        raise AppError(403, "not_quote_owner", "只有创建人可以修改自己的草稿。")
    ignored = find_ignored_amount_fields(raw or {})
    warn_ignored_amounts(ignored)
    rule_set = pricing.load_published_rule_set(session, principal.site_id)
    total, trace = pricing.calculate(rule_set, lines, member_tier, contract_months)
    now = utcnow()
    quote.lines = [dict(line) for line in lines]
    quote.member_tier = member_tier
    quote.contract_months = contract_months
    quote.request_payload = {"lines": [dict(line) for line in lines], "context": {"member_tier": member_tier, "contract_months": contract_months}}
    quote.ignored_amount_fields = ignored
    quote.rule_set_id = _uuid_of(rule_set.rule_set_id)
    quote.rule_version = rule_set.version
    quote.total_fen = total
    quote.calc_trace = trace
    if valid_until is not None:
        quote.valid_until = _effective_valid_until(valid_until, now)
    quote.updated_at = now
    session.flush()
    _log_event(session, quote, "update", principal.user_id, {"total_fen": total})
    return quote


def submit(session: Session, principal: Principal, quote_id: str) -> Quote:
    """提交审批：draft -> pending_approval；若规则表已发布新版本则 409 rule_outdated。"""
    require(principal, "doc.quote.write")
    quote = _load_quote(session, quote_id)
    if quote.status != STATUS_DRAFT:
        raise AppError(409, "quote_not_draft", "只有草稿可以提交，当前状态：" + quote.status)
    if quote.created_by != principal.user_id:
        raise AppError(403, "not_quote_owner", "只有创建人可以提交自己的报价单。")
    latest = pricing.load_published_rule_set(session, principal.site_id)
    if latest.version != quote.rule_version:
        raise AppError(
            409,
            "rule_outdated",
            "规则表已发布新版本，请选择按新版重算或继续。",
            {"current_rule_version": latest.version, "quote_rule_version": quote.rule_version, "current_rule_set_id": latest.rule_set_id},
        )
    now = utcnow()
    quote.status = STATUS_PENDING
    quote.submitted_at = now
    quote.updated_at = now
    session.flush()
    _log_event(session, quote, "submit", principal.user_id, {"rule_version": quote.rule_version})
    return quote


def approve(session: Session, principal: Principal, quote_id: str) -> Quote:
    """审批通过：生成正式编号。"""
    quote = _load_quote(session, quote_id)
    # 自审检查放在权限检查之前：创建人无论是否具备审批权限，都应明确得到 self_approval_forbidden
    if quote.created_by == principal.user_id:
        raise AppError(403, "self_approval_forbidden", "创建人不能审批自己创建的报价单。")
    require(principal, PERM_APPROVE)
    if quote.status != STATUS_PENDING:
        raise AppError(409, "quote_not_pending", "只有待审批的报价单可以审批，当前状态：" + quote.status)
    now = utcnow()
    # 锁顺序固定：先报价单行锁，再计数表行锁
    session.execute(
        select(Quote).where(Quote.id == quote.id).with_for_update()
    )
    quote_no, seq = numbering.issue_quote_no(session, quote.site_id, _site_code_of(quote), now)
    quote.status = STATUS_APPROVED
    quote.quote_no = quote_no
    quote.decided_at = now
    quote.decided_by = principal.user_id
    quote.updated_at = now
    session.flush()
    _log_event(session, quote, "approve", principal.user_id, {"quote_no": quote_no, "seq": seq})
    return quote


def reject(session: Session, principal: Principal, quote_id: str, reason: str) -> Quote:
    """驳回：原因必填；创建人同样不能审批自己的单子。"""
    quote = _load_quote(session, quote_id)
    # 自审检查放在权限检查之前，与 approve 保持一致
    if quote.created_by == principal.user_id:
        raise AppError(403, "self_approval_forbidden", "创建人不能审批自己创建的报价单。")
    require(principal, PERM_APPROVE)
    if quote.status != STATUS_PENDING:
        raise AppError(409, "quote_not_pending", "只有待审批的报价单可以驳回，当前状态：" + quote.status)
    now = utcnow()
    quote.status = STATUS_REJECTED
    quote.reject_reason = reason
    quote.decided_at = now
    quote.decided_by = principal.user_id
    quote.updated_at = now
    session.flush()
    _log_event(session, quote, "reject", principal.user_id, {"reason": reason})
    return quote


def mark_sent(session: Session, principal: Principal, quote_id: str) -> Quote:
    """线下发出后手动标记；系统不自动向外发送。"""
    require(principal, "doc.quote.write")
    quote = _load_quote(session, quote_id)
    if quote.status != STATUS_APPROVED:
        raise AppError(409, "quote_not_approved", "只有已审批通过的报价单可以标记已发出，当前状态：" + quote.status)
    now = utcnow()
    quote.status = STATUS_SENT
    quote.sent_at = now
    quote.updated_at = now
    session.flush()
    _log_event(session, quote, "mark_sent", principal.user_id, {"quote_no": quote.quote_no})
    return quote


def void_quote(session: Session, principal: Principal, quote_id: str, reason: str) -> Quote:
    """作废：原因必填。"""
    require(principal, "doc.quote.write")
    quote = _load_quote(session, quote_id)
    if quote.status in (STATUS_VOIDED, STATUS_EXPIRED):
        raise AppError(409, "quote_already_closed", "报价单已是终态：" + quote.status)
    now = utcnow()
    quote.status = STATUS_VOIDED
    quote.void_reason = reason
    quote.updated_at = now
    session.flush()
    _log_event(session, quote, "void", principal.user_id, {"reason": reason})
    return quote


def expire_overdue_quotes(session: Session, now: datetime | None = None) -> dict[str, Any]:
    """过期任务：把超过 valid_until 的 approved / sent 报价单置为 expired。"""
    moment = now or utcnow()
    rows = session.execute(
        select(Quote).where(
            Quote.status.in_([STATUS_APPROVED, STATUS_SENT]),
            Quote.deleted_at.is_(None),
            Quote.valid_until < moment,
        )
    ).scalars().all()
    expired_ids: list[str] = []
    for quote in rows:
        quote.status = STATUS_EXPIRED
        quote.expired_at = moment
        quote.updated_at = moment
        expired_ids.append(str(quote.id))
        _log_event(session, quote, "expire", "system:expiry-job", {"valid_until": quote.valid_until.isoformat()})
    session.flush()
    return {"ran_at": moment, "scanned": len(rows), "expired": len(expired_ids), "expired_ids": expired_ids}

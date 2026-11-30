"""报价单接口。

路由前缀 /api/doc/quotes，与需求原文一致：
  POST /api/doc/quotes/preview      试算，不落库
  POST /api/doc/quotes              创建 draft
  PUT  /api/doc/quotes/{id}         仅 draft 可改，改后重算
  POST /api/doc/quotes/{id}/submit  进入 pending_approval
  POST /api/doc/quotes/{id}/approve 审批通过并生成正式编号
  POST /api/doc/quotes/{id}/reject  驳回，原因必填
  POST /api/doc/quotes/{id}/mark-sent 线下发出后手动标记
  POST /api/doc/quotes/{id}/void    作废，原因必填
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.db import get_session
from app.errors import AppError
from app.iam import Principal, resolve_principal
from app.schemas import (
    ActionResponse,
    QuoteCreateRequest,
    QuoteOut,
    QuotePreviewRequest,
    QuotePreviewResponse,
    QuoteUpdateRequest,
    RejectRequest,
    VoidRequest,
)
from app.services import quotes as quote_service

router = APIRouter(prefix="/api/doc/quotes", tags=["quotes"])


def _lines_of(payload: QuotePreviewRequest) -> list[dict]:
    return [line.model_dump() for line in payload.lines]


@router.post("/preview", response_model=QuotePreviewResponse, summary="报价试算（不落库）")
def preview_quote(
    payload: QuotePreviewRequest,
    request: Request,
    principal: Principal = Depends(resolve_principal),
    session: Session = Depends(get_session),
) -> QuotePreviewResponse:
    result = quote_service.preview(
        session,
        principal,
        _lines_of(payload),
        payload.context.member_tier,
        payload.context.contract_months,
        raw=payload.model_dump(),
    )
    return QuotePreviewResponse(**result)


@router.post("", response_model=QuoteOut, status_code=status.HTTP_201_CREATED, summary="创建报价单草稿")
def create_quote(
    payload: QuoteCreateRequest,
    request: Request,
    principal: Principal = Depends(resolve_principal),
    session: Session = Depends(get_session),
) -> QuoteOut:
    quote = quote_service.create_draft(
        session,
        principal,
        _lines_of(payload),
        payload.context.member_tier,
        payload.context.contract_months,
        raw=payload.model_dump(),
        valid_until=payload.valid_until,
        site_code=payload.site_code,
    )
    session.commit()
    return QuoteOut(**quote_service.to_dict(quote))


@router.put("/{quote_id}", response_model=QuoteOut, summary="修改报价单草稿并重算")
def update_quote(
    quote_id: str,
    payload: QuoteUpdateRequest,
    request: Request,
    principal: Principal = Depends(resolve_principal),
    session: Session = Depends(get_session),
) -> QuoteOut:
    quote = quote_service.update_draft(
        session,
        principal,
        quote_id,
        _lines_of(payload),
        payload.context.member_tier,
        payload.context.contract_months,
        raw=payload.model_dump(),
        valid_until=payload.valid_until,
    )
    session.commit()
    return QuoteOut(**quote_service.to_dict(quote))


@router.post("/{quote_id}/submit", response_model=ActionResponse, summary="提交审批")
def submit_quote(
    quote_id: str,
    principal: Principal = Depends(resolve_principal),
    session: Session = Depends(get_session),
) -> ActionResponse:
    quote = quote_service.submit(session, principal, quote_id)
    session.commit()
    return ActionResponse(id=str(quote.id), status=quote.status, quote_no=quote.quote_no, message="已提交审批。")


@router.post("/{quote_id}/approve", response_model=ActionResponse, summary="审批通过并生成正式编号")
def approve_quote(
    quote_id: str,
    principal: Principal = Depends(resolve_principal),
    session: Session = Depends(get_session),
) -> ActionResponse:
    quote = quote_service.approve(session, principal, quote_id)
    session.commit()
    return ActionResponse(id=str(quote.id), status=quote.status, quote_no=quote.quote_no, message="审批通过，已生成正式编号。")


@router.post("/{quote_id}/reject", response_model=ActionResponse, summary="驳回报价单")
def reject_quote(
    quote_id: str,
    payload: RejectRequest,
    principal: Principal = Depends(resolve_principal),
    session: Session = Depends(get_session),
) -> ActionResponse:
    quote = quote_service.reject(session, principal, quote_id, payload.reason)
    session.commit()
    return ActionResponse(id=str(quote.id), status=quote.status, quote_no=quote.quote_no, message="已驳回。")


@router.post("/{quote_id}/mark-sent", response_model=ActionResponse, summary="标记为已发出（线下发出后手动标记）")
def mark_sent(
    quote_id: str,
    principal: Principal = Depends(resolve_principal),
    session: Session = Depends(get_session),
) -> ActionResponse:
    quote = quote_service.mark_sent(session, principal, quote_id)
    session.commit()
    return ActionResponse(id=str(quote.id), status=quote.status, quote_no=quote.quote_no, message="已标记为发出，系统不自动向外发送。")


@router.post("/{quote_id}/void", response_model=ActionResponse, summary="作废报价单")
def void_quote(
    quote_id: str,
    payload: VoidRequest,
    principal: Principal = Depends(resolve_principal),
    session: Session = Depends(get_session),
) -> ActionResponse:
    quote = quote_service.void_quote(session, principal, quote_id, payload.reason)
    session.commit()
    return ActionResponse(id=str(quote.id), status=quote.status, quote_no=quote.quote_no, message="已作废。")

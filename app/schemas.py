"""请求与响应模型。

金额字段一律为整数「分」。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class QuoteLineIn(BaseModel):
    """报价明细输入。"""

    model_config = ConfigDict(extra="allow")

    code: str = Field(min_length=1, max_length=64, description="明细编码，对应规则表中的行项目")
    qty: int = Field(gt=0, le=1_000_000, description="数量")
    name: str | None = Field(default=None, max_length=200, description="明细名称，仅用于展示")


class QuoteContextIn(BaseModel):
    """试算上下文。"""

    model_config = ConfigDict(extra="allow")

    member_tier: str = Field(min_length=1, max_length=32, description="会员等级")
    contract_months: int = Field(ge=1, le=60, description="签约月数")


class QuotePreviewRequest(BaseModel):
    """试算请求：不落库。"""

    model_config = ConfigDict(extra="allow")

    lines: list[QuoteLineIn] = Field(min_length=1)
    context: QuoteContextIn


class QuoteCreateRequest(QuotePreviewRequest):
    """创建草稿请求。"""

    valid_until: datetime | None = Field(default=None, description="有效期截止时间，缺省按环境变量配置的天数推算")
    site_code: str | None = Field(default=None, max_length=32, description="场地编码，缺省取环境变量")


class QuoteUpdateRequest(QuotePreviewRequest):
    """修改草稿请求。"""

    valid_until: datetime | None = None


class CalcLineOut(BaseModel):
    step: str
    amount_fen: int | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class QuotePreviewResponse(BaseModel):
    """试算结果。"""

    total_fen: int = Field(description="引擎计算出的总额，单位分")
    currency: str = "CNY"
    rule_set_id: str
    rule_version: int
    calc_trace: list[dict[str, Any]] = Field(default_factory=list)
    ignored_amount_fields: list[str] = Field(default_factory=list, description="被忽略的请求体金额字段")


class QuoteOut(BaseModel):
    """报价单响应。"""

    id: str
    status: str
    site_code: str
    member_tier: str
    contract_months: int
    total_fen: int
    currency: str = "CNY"
    rule_set_id: str
    rule_version: int
    valid_until: datetime
    quote_no: str | None = None
    created_by: str
    ignored_amount_fields: list[str] = Field(default_factory=list)
    calc_trace: list[dict[str, Any]] = Field(default_factory=list)
    reject_reason: str | None = None
    void_reason: str | None = None
    created_at: datetime
    updated_at: datetime


class ActionResponse(BaseModel):
    """通用动作响应。"""

    id: str
    status: str
    quote_no: str | None = None
    message: str


class RejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=512, description="驳回原因，必填")


class VoidRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=512, description="作废原因，必填")


class ExpiryReport(BaseModel):
    """过期任务执行结果。"""

    ran_at: datetime
    scanned: int
    expired: int
    expired_ids: list[str] = Field(default_factory=list)

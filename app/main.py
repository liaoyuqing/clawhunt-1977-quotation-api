"""FastAPI 应用入口。"""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.quotes import router as quotes_router
from app.errors import AppError

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

app = FastAPI(
    title="会员空间平台 · 报价单接口",
    version="1.0.0",
    description="S5-DOC-032：报价单试算、创建、审批流转与正式编号。",
)

app.include_router(quotes_router)


@app.exception_handler(AppError)
def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
    """业务错误统一返回 {"code","message"} 结构。"""
    return JSONResponse(status_code=exc.status_code, content=exc.payload())


@app.get("/healthz", tags=["ops"], summary="健康检查")
def healthz() -> dict[str, str]:
    return {"status": "ok"}

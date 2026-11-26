"""闭合阻塞派修接口：阻塞清单核对、派修单流转、字段补正仲裁与隔离领办回补。

路径前缀 /api/closure，必须先于通用资源路由 /api/{module} 注册，
否则固定路径会被动态模块路径抢先匹配。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.schemas import ActionResult
from app.services import service_for
from app.services.closure_dispatch import ClosureDispatchService

router = APIRouter(prefix="/api/closure", tags=["闭合阻塞派修"])


def _service() -> ClosureDispatchService:
    service = service_for("closure_dispatch")
    assert isinstance(service, ClosureDispatchService)
    return service


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class DispatchPayload(BaseModel):
    batch: str
    rows: list[int] = Field(default_factory=list)
    dispatcher: str = "值班员"


class DispatchValuePayload(BaseModel):
    row: int
    value: str


class CorrectionPayload(BaseModel):
    batch: str
    row: int
    field: str
    submitter: str = "另一班"
    value: str | None = None


class CorrectionValuePayload(BaseModel):
    value: str


class ClaimPayload(BaseModel):
    batch: str
    row: int
    reviewer: str = "复核员"


class ReinstatePayload(BaseModel):
    batch: str
    row: int
    reviewer: str = "复核员"
    conclusion: str = "人工修正回补"


class ClosePayload(BaseModel):
    batch: str


@router.get("/blockers")
def closure_blockers(batch: str = Query(...)) -> dict[str, Any]:
    """闭合阻塞清单：服务端核对真实缺字段与待复核隔离行。"""
    ok, message, board = _service().closure_board(batch.strip())
    if not ok or board is None:
        raise HTTPException(status_code=404, detail=message)
    return board


@router.post("/dispatch", response_model=ActionResult)
def create_dispatch(payload: DispatchPayload) -> ActionResult:
    """发起派修：把选中的阻塞原行范围交给坏行隔离。"""
    ok, message, order = _service().create_dispatch(
        payload.batch.strip(), payload.rows,
        payload.dispatcher.strip() or "值班员", _now())
    return ActionResult(ok=ok, message=message, entry=order)


@router.get("/dispatch/{order_no}")
def dispatch_detail(order_no: str) -> dict[str, Any]:
    """派修单回查：打开时的字段错误与隔离依据快照 + 当前明细。"""
    ok, message, detail = _service().dispatch_detail(order_no)
    if not ok:
        raise HTTPException(status_code=404, detail=message)
    return detail


@router.post("/dispatch/{order_no}/values", response_model=ActionResult)
def submit_dispatch_value(order_no: str, payload: DispatchValuePayload) -> ActionResult:
    """派修端提交某缺字段行的修订值，服务端仲裁唯一确认。"""
    ok, message, receipt = _service().submit_dispatch_value(
        order_no, str(payload.row), payload.value, _now())
    return ActionResult(
        ok=ok, message=message, entry={"回执": receipt} if receipt else None)


@router.post("/correction", response_model=ActionResult)
def create_correction(payload: CorrectionPayload) -> ActionResult:
    """登记字段补正单（另一路工单），可附带补正值直接参与仲裁。"""
    ok, message, entry = _service().create_correction(
        payload.batch.strip(), str(payload.row), payload.field.strip(),
        payload.submitter.strip() or "另一班", payload.value, _now())
    return ActionResult(ok=ok, message=message, entry=entry)


@router.post("/correction/{order_no}/values", response_model=ActionResult)
def submit_correction_value(order_no: str, payload: CorrectionValuePayload) -> ActionResult:
    """补正单提交修订值；已确认的行回执被接手，重放回执不重复生效。"""
    ok, message, receipt = _service().submit_correction_value(
        order_no, payload.value, _now())
    return ActionResult(
        ok=ok, message=message, entry={"回执": receipt} if receipt else None)


@router.post("/claim", response_model=ActionResult)
def claim_isolation(payload: ClaimPayload) -> ActionResult:
    """坏行隔离领办：只有当前仍隔离的原行可以领办复核。"""
    ok, message, entry = _service().claim_isolation(
        payload.batch.strip(), str(payload.row),
        payload.reviewer.strip() or "复核员")
    return ActionResult(ok=ok, message=message, entry=entry)


@router.post("/reinstate", response_model=ActionResult)
def reinstate_isolation(payload: ReinstatePayload) -> ActionResult:
    """隔离回补：复核结论同步闭合清单，批次行数按真实明细回补。"""
    ok, message, entry = _service().reinstate_isolation(
        payload.batch.strip(), str(payload.row),
        payload.reviewer.strip() or "复核员",
        payload.conclusion.strip() or "人工修正回补", _now())
    return ActionResult(ok=ok, message=message, entry=entry)


@router.post("/close", response_model=ActionResult)
def close_batch(payload: ClosePayload) -> ActionResult:
    """按实际回补结果继续闭合批次。"""
    ok, message, entry = _service().close_batch(payload.batch.strip(), _now())
    return ActionResult(ok=ok, message=message, entry=entry)

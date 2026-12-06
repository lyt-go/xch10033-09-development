"""质控接岗工作流专用接口。

在统一资源路由之外提供语义化端点（补考合格确认、接岗凭据、现场单领取/提交/
签结/交回/派发、主管看板）。同一组处理函数同时挂载在多组路径下，
便于不同调用习惯（/api/qc-workflow、/api/qc、/api/quality-control 以及
既有模块命名空间 /api/training_record、/api/quality_control）访问。

业务判定全部在 app.services.qc_workflow 中，路由层只做上下文合并与序列化。
"""
from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Body, HTTPException, Request

from app.services.qc_workflow import (
    qc_workflow,
    flatten_context,
)

router = APIRouter(prefix="/api", tags=["质控接岗工作流"])

# 路径别名：主路径 + 两套短前缀 + 既有质控模块命名空间。
WF = "/qc-workflow"
QC = "/qc"
QC_ALIAS = "/quality-control"
QC_MODULE = "/quality_control"


def _register_multi(method: str, paths: tuple[str, ...]) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """把同一个处理函数注册到多个路径（本版 FastAPI 的装饰器只接受单个路径字符串）。

    显式给定带序号的 operation_id，避免连字符别名（/quality-control）与下划线
    别名（/quality_control）经 FastAPI 的 \\W 归一化后产生重复 Operation ID。
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        for index, path in enumerate(paths):
            getattr(router, method)(path, operation_id=f"{func.__name__}_{index}")(func)
        return func

    return decorator


def multi_get(*paths: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    return _register_multi("get", paths)


def multi_post(*paths: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    return _register_multi("post", paths)


def _request_context(request: Request, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """合并查询参数、账号请求头与请求体（含 values/context 嵌套）。"""
    query: dict[str, Any] = {}
    for key, value in request.query_params.multi_items():
        query.setdefault(key, value)
    headers: dict[str, Any] = {}
    for header in ("x-operator", "x-account", "x-user", "x-actor", "x-operator-name"):
        if header in request.headers:
            headers[header] = request.headers[header]
    return flatten_context(query, headers, payload or {})


def _ok_or_404_get(row: dict[str, Any] | None, entity: str, ref: Any) -> dict[str, Any]:
    if row is None:
        raise HTTPException(status_code=404, detail=f"{entity} {ref} 不存在或已归档")
    return row


# ========== 主管看板 ==========

@multi_get(f"{WF}/board", f"{QC}/board", f"{QC_ALIAS}/board")
def workflow_board() -> dict[str, Any]:
    return qc_workflow.board()


@multi_get(f"{WF}/overview", f"{QC}/overview", f"{QC_ALIAS}/overview")
def workflow_overview() -> dict[str, Any]:
    return qc_workflow.board()


# ========== 补考合格确认（培训 → 质控通知 / 签发凭据） ==========

@multi_post(f"{WF}/confirm-makeup", f"{QC}/confirm-makeup", f"{QC_ALIAS}/confirm-makeup")
async def confirm_makeup(request: Request, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    ctx = _request_context(request, payload)
    training_id = ctx.get("training_id") or ctx.get("training_record_id") or ctx.get("培训记录ID")
    return qc_workflow.confirm_makeup(ctx, training_id=training_id)


@multi_post("/training_record/makeup-confirm", "/training_record/confirm-makeup")
async def confirm_makeup_flat(request: Request, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    ctx = _request_context(request, payload)
    training_id = ctx.get("training_id") or ctx.get("training_record_id") or ctx.get("培训记录ID")
    return qc_workflow.confirm_makeup(ctx, training_id=training_id)


@multi_post("/training_record/{entry_id}/makeup-confirm", "/training_record/{entry_id}/confirm-makeup")
async def confirm_makeup_path(
    entry_id: int,
    request: Request,
    payload: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    ctx = _request_context(request, payload)
    return qc_workflow.confirm_makeup(ctx, training_id=entry_id)


# ========== 质控接岗凭据 ==========

@multi_get(f"{WF}/credentials", f"{QC}/credentials", f"{QC_ALIAS}/credentials")
def list_credentials(
    project: str | None = None,
    person: str | None = None,
    account: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    items = qc_workflow.list_credentials(project=project, person=person, account=account, status=status)
    return {"items": items, "total": len(items)}


@multi_get(f"{WF}/credentials/{{ref}}", f"{QC}/credentials/{{ref}}", f"{QC_ALIAS}/credentials/{{ref}}")
def get_credential(ref: str) -> dict[str, Any]:
    return _ok_or_404_get(qc_workflow.get_credential(ref), "质控接岗凭据", ref)


# ========== 现场单 / 待办检查 ==========

@multi_get(f"{WF}/tickets", f"{QC}/tickets", f"{QC_ALIAS}/tickets", f"{QC_MODULE}/tickets")
def list_tickets(
    project: str | None = None,
    status: str | None = None,
    handler: str | None = None,
    ticket_no: str | None = None,
    ticket_type: str | None = None,
) -> dict[str, Any]:
    items = qc_workflow.list_tickets(
        project=project, status=status, handler=handler,
        ticket_no=ticket_no, ticket_type=ticket_type,
    )
    return {"items": items, "total": len(items)}


@multi_post(f"{WF}/tickets", f"{QC}/tickets", f"{QC_ALIAS}/tickets", f"{QC_MODULE}/tickets")
async def create_ticket(request: Request, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    ctx = _request_context(request, payload)
    return qc_workflow.create_ticket(ctx)


@multi_post(f"{WF}/dispatch", f"{QC}/dispatch", f"{QC_ALIAS}/dispatch")
async def dispatch_ticket(request: Request, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """质控主管派发待办检查（创建一张「待办检查」单据）。"""
    ctx = _request_context(request, payload)
    if not ctx.get("ticket_type") and not str(payload.get("单据类型", "")).strip():
        ctx["ticket_type"] = "待办检查"
    return qc_workflow.create_ticket(ctx)


@multi_get(f"{WF}/tickets/{{ref}}", f"{QC}/tickets/{{ref}}", f"{QC_ALIAS}/tickets/{{ref}}", f"{QC_MODULE}/tickets/{{ref}}")
def get_ticket(ref: str) -> dict[str, Any]:
    return _ok_or_404_get(qc_workflow.get_ticket(ref), "质控现场单", ref)


async def _ticket_action(ref: str, action: str, request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    ctx = _request_context(request, payload)
    return qc_workflow.perform_ticket_action(ref, action, ctx)


@multi_post(
    f"{WF}/tickets/{{ref}}/claim", f"{QC}/tickets/{{ref}}/claim",
    f"{QC_ALIAS}/tickets/{{ref}}/claim", f"{QC_MODULE}/tickets/{{ref}}/claim",
    f"{WF}/tickets/{{ref}}/receive", f"{QC}/tickets/{{ref}}/receive",
)
async def claim_ticket(ref: str, request: Request, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return await _ticket_action(ref, "领取任务", request, payload)


@multi_post(
    f"{WF}/tickets/{{ref}}/submit", f"{QC}/tickets/{{ref}}/submit",
    f"{QC_ALIAS}/tickets/{{ref}}/submit", f"{QC_MODULE}/tickets/{{ref}}/submit",
)
async def submit_ticket(ref: str, request: Request, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return await _ticket_action(ref, "提交", request, payload)


@multi_post(
    f"{WF}/tickets/{{ref}}/close", f"{QC}/tickets/{{ref}}/close",
    f"{QC_ALIAS}/tickets/{{ref}}/close", f"{QC_MODULE}/tickets/{{ref}}/close",
    f"{WF}/tickets/{{ref}}/sign", f"{QC}/tickets/{{ref}}/sign",
)
async def close_ticket(ref: str, request: Request, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return await _ticket_action(ref, "签结", request, payload)


@multi_post(
    f"{WF}/tickets/{{ref}}/handback", f"{QC}/tickets/{{ref}}/handback",
    f"{QC_ALIAS}/tickets/{{ref}}/handback", f"{QC_MODULE}/tickets/{{ref}}/handback",
    f"{WF}/tickets/{{ref}}/return", f"{QC}/tickets/{{ref}}/return",
)
async def handback_ticket(ref: str, request: Request, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return await _ticket_action(ref, "交回", request, payload)


@multi_post(
    f"{WF}/tickets/{{ref}}/dispatch", f"{QC}/tickets/{{ref}}/dispatch",
    f"{QC_ALIAS}/tickets/{{ref}}/dispatch", f"{QC_MODULE}/tickets/{{ref}}/dispatch",
)
async def redispatch_ticket(ref: str, request: Request, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return await _ticket_action(ref, "派发", request, payload)

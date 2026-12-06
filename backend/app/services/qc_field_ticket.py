"""质控现场单领域服务：通用资源路由 /api/qc_field_ticket 的分派适配器。

真正的状态流转与业务校验在 app.services.qc_workflow 中统一实现，
本类只负责把通用资源接口的登记/动作约定适配到工作流核心，
使现场单也能像其他 18 个模块一样通过统一的列表/详情/动作接口访问。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.qc_workflow import TICKET_ACTION_MAP, flatten_context, qc_workflow


def payload_to_dict(payload: Any) -> dict[str, Any]:
    if payload is None:
        return {}
    if isinstance(payload, dict):
        return payload
    model_dump = getattr(payload, "model_dump", None)
    if callable(model_dump):
        try:
            return model_dump(exclude_none=True)
        except TypeError:
            return model_dump()
    return dict(getattr(payload, "__dict__", {}) or {})


def outcome_to_action_tuple(
    outcome: dict[str, Any], entity_key: str
) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
    """统一资源动作契约：失败时 entry 必须为 None（路由据此返回 ok=False），
    业务上下文（如被拒绝的现场单）仍放在 data 中。"""
    if not outcome.get("ok"):
        return None, outcome.get("message", "操作失败"), outcome.get("data")
    return outcome.get(entity_key), outcome.get("message", "操作完成"), outcome.get("data")


class QcFieldTicketService(BaseModuleService):
    MODULE = "qc_field_ticket"
    ENTITY = "质控现场单"
    OPERATION_TERM = "派发现场单"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "现场单编号", "单据类型", "质控项目", "任务标题", "状态",
        "派发人", "派发时间", "当前经办人", "当前经办账号", "经办角色", "领取时间",
        "提交结果", "提交时间", "签结结果", "签结结论", "签结人", "签结时间",
        "真实经办人", "真实经办账号", "真实经办角色", "关联凭据编号",
        "交回状态", "交回人", "交回时间", "交回原因", "备注说明",
    ]
    REQUIRED_FIELDS = ["质控项目"]
    STATUS_ORDER = ["待领取", "处理中", "待签结", "已签结"]
    ACTION_RULES = {
        "派发": "待领取",
        "领取任务": "处理中",
        "提交": "待签结",
        "签结": "已签结",
        "交回": "待领取",
    }
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        outcome = qc_workflow.create_ticket(values or {})
        if outcome.get("ok"):
            return outcome["ticket"], []
        return None, ["质控项目"]

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        raw = flatten_context(payload_to_dict(payload))
        if str(action or "").strip().casefold() in TICKET_ACTION_MAP:
            ref = raw.get("ticket_no") or raw.get("现场单编号") or entry_id
            outcome = qc_workflow.perform_ticket_action(ref, action, raw)
            return outcome_to_action_tuple(outcome, "ticket")
        return super().run_action(entry_id, action, payload)


class QcCredentialService(BaseModuleService):
    MODULE = "qc_credential"
    ENTITY = "质控接岗凭据"
    OPERATION_TERM = "签发接岗凭据"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "凭据编号", "检验员", "检验员账号", "质控项目", "培训主题", "补考结论",
        "凭据状态", "签发时间", "核销现场单编号", "核销时间", "核销经办账号", "备注说明",
    ]
    REQUIRED_FIELDS = ["检验员", "质控项目"]
    STATUS_ORDER = ["待核销", "已核销"]
    ACTION_RULES = {"核销": "已核销"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        outcome = qc_workflow.create_credential_direct(values or {})
        if outcome.get("ok"):
            return outcome["credential"], []
        return None, ["检验员", "质控项目"]

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        raw = flatten_context(payload_to_dict(payload))
        normalized = str(action or "").strip().casefold()
        if normalized in {"核销", "核销凭据", "redeem"}:
            ref = raw.get("credential_no") or raw.get("凭据编号") or entry_id
            outcome = qc_workflow.redeem_credential(ref, raw)
            return outcome_to_action_tuple(outcome, "credential")
        return super().run_action(entry_id, action, payload)

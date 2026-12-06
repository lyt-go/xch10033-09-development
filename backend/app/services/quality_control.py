"""质量控制领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

除通用质控记录（质控项目批次台账）外，本服务还把「领取任务 / 提交 / 签结 /
交回 / 派发」等质控现场单动作分派到 qc_workflow 工作流核心，
使质量控制页面上的接岗核销、现场单流转与既有统一动作接口保持同一套入口。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.qc_field_ticket import outcome_to_action_tuple, payload_to_dict
from app.services.qc_workflow import TICKET_ACTION_MAP, flatten_context, qc_workflow


class QualityControlService(BaseModuleService):
    MODULE = "quality_control"
    ENTITY = "质控记录"
    OPERATION_TERM = "质控登记"
    ACTION_HOLD = None
    LIST_FIELDS = ["质控项目", "质控措施", "平行样", "空白样", "加标回收", "质控员", "质控日期", "备注说明"]
    REQUIRED_FIELDS = ["质控项目", "质控措施", "平行样"]
    STATUS_ORDER = ["待质控", "已质控", "合格", "不合格", "已整改"]
    ACTION_RULES = {"质控登记": "已质控", "记录结果": "合格", "判定合格": "不合格", "整改处理": "已整改"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values = values or {}
        ticket_like_keys = (
            "现场单编号", "单据类型", "任务标题", "ticket_no", "ticket_type", "task_title",
            "当前经办人", "领取任务",
        )
        if any(str(key) in values for key in ticket_like_keys):
            outcome = qc_workflow.create_ticket(values)
            if outcome.get("ok"):
                return outcome["ticket"], []
            return None, ["质控项目"]
        return super().create_entry(values)

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        if str(action or "").strip().casefold() in TICKET_ACTION_MAP:
            raw = flatten_context(payload_to_dict(payload))
            ref = raw.get("ticket_no") or raw.get("现场单编号") or entry_id
            outcome = qc_workflow.perform_ticket_action(ref, action, raw)
            return outcome_to_action_tuple(outcome, "ticket")
        return super().run_action(entry_id, action, payload)

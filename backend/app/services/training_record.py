"""技术培训领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

补考环节新增「补考合格确认」动作：确认原检验员的补考接岗资格后，
在质量控制域签发「质控接岗凭据」并恢复其原质控工作待办
（领域逻辑见 app.services.qc_workflow）。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.qc_workflow import CONFIRM_ACTIONS, flatten_context, qc_workflow


class TrainingRecordService(BaseModuleService):
    MODULE = "training_record"
    ENTITY = "培训记录"
    OPERATION_TERM = "组织培训"
    ACTION_HOLD = None
    LIST_FIELDS = ["培训主题", "培训对象", "培训讲师", "培训内容", "培训时长", "考核结果", "培训日期", "备注说明"]
    REQUIRED_FIELDS = ["培训主题", "培训对象", "培训讲师"]
    STATUS_ORDER = ["待培训", "培训中", "已完成", "考核通过", "需补考"]
    ACTION_RULES = {
        "组织培训": "培训中",
        "开展培训": "已完成",
        "考核评分": "考核通过",
        "安排补考": "需补考",
        # 补考合格确认的目标状态仍是「考核通过」，但该动作另有跨模块副作用：
        # 签发质控接岗凭据（见 run_action 拦截）。
        "补考合格确认": "考核通过",
    }
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        if str(action or "").strip() in CONFIRM_ACTIONS:
            raw = self._payload_to_dict(payload)
            ctx = flatten_context(raw)
            outcome = qc_workflow.confirm_makeup(ctx, training_id=entry_id)
            if not outcome.get("ok"):
                return None, outcome["message"], outcome.get("data")
            return outcome.get("training") or outcome.get("credential"), outcome["message"], outcome.get("data")
        return super().run_action(entry_id, action, payload)

    @staticmethod
    def _payload_to_dict(payload: Any) -> dict[str, Any]:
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

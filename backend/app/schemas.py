"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None
    # 跨模块动作的附带产物（如补考确认签发的接岗凭据、领取核销后的凭据）。
    data: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    # 业务动作可能携带经办人账号、质控项目、凭据编号、结果等上下文，
    # 这些字段由各领域服务按需读取；未声明的额外字段也保留下来。
    model_config = ConfigDict(extra="allow")

    action: str
    remark: str | None = None
    operator: str | None = None
    operator_name: str | None = None
    account: str | None = None
    actor: str | None = None
    inspector: str | None = None
    qc_project: str | None = None
    credential_no: str | None = None
    ticket_no: str | None = None
    result: str | None = None
    role: str | None = None
    values: dict[str, Any] = Field(default_factory=dict)
    context: dict[str, Any] = Field(default_factory=dict)

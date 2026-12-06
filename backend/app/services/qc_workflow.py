"""质控接岗工作流核心领域服务。

覆盖任务书描述的完整链路：

1. 技术培训的「补考合格确认」动作 → 按 (检验员, 质控项目) 签发「质控接岗凭据」，
   同时把培训记录置为考核通过，并在质控域形成合格人员的恢复待办；
2. 临时代办可领取同一质控项目的多张现场单，领取即成为该单唯一当前经办；
3. 现场单支持提交结果与签结；签结后真实经办人与结果冻结，任何重复确认、
   重复签结都不得改写原签结；
4. 领取任务时核销与「检验员 + 质控项目」匹配的未使用接岗凭据；不同质控项目的
   资格严格分开，另一科的凭据不能领取本项目现场单；
5. 未签结现场单可由当前经办交回，质控主管可从原单查看代办交回状态并继续派发。

所有跨表写入在同一个 sqlite 事务内完成（training_record / qc_credential /
qc_field_ticket 三张模块表），避免通用 store 单模块事务的嵌套锁问题。
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from typing import Any, Iterator

from app.store import Store, store

TRAINING_MODULE = "training_record"
CREDENTIAL_MODULE = "qc_credential"
TICKET_MODULE = "qc_field_ticket"

# 补考合格确认动作的各种叫法（任务书与历史动作命名习惯）。
CONFIRM_ACTIONS = {
    "补考合格确认",
    "确认补考合格",
    "确认补考接岗资格",
    "确认接岗资格",
    "补考通过确认",
    "补考合格",
}
CLAIM_ACTIONS = {"领取任务", "领取", "认领任务", "认领", "claim"}
SUBMIT_ACTIONS = {"提交", "提交结果", "提交现场单", "提交检测结果", "submit"}
CLOSE_ACTIONS = {
    "签结",
    "签结现场单",
    "现场单签结",
    "签结提交",
    "办结签结",
    "关闭现场单",
    "close",
    "sign",
}
HANDBACK_ACTIONS = {"交回", "交回任务", "退回任务", "交还现场单", "handback", "release"}
DISPATCH_ACTIONS = {"派发", "派发待办", "派发待办检查", "重新派发", "dispatch"}
CREDENTIAL_REDEEM_ACTIONS = {"核销", "核销凭据", "redeem"}

TICKET_ACTION_MAP: dict[str, str] = {}
for _action, _canonical in (
    *((a, "claim") for a in CLAIM_ACTIONS),
    *((a, "submit") for a in SUBMIT_ACTIONS),
    *((a, "close") for a in CLOSE_ACTIONS),
    *((a, "handback") for a in HANDBACK_ACTIONS),
    *((a, "dispatch") for a in DISPATCH_ACTIONS),
):
    TICKET_ACTION_MAP[_action.casefold()] = _canonical

CREDENTIAL_ACTION_MAP = {a.casefold(): "redeem" for a in CREDENTIAL_REDEEM_ACTIONS}

TICKET_STATUS_PENDING = "待领取"
TICKET_STATUS_PROCESSING = "处理中"
TICKET_STATUS_SUBMITTED = "待签结"
TICKET_STATUS_CLOSED = "已签结"

CREDENTIAL_STATUS_ACTIVE = "待核销"
CREDENTIAL_STATUS_USED = "已核销"

ROLE_TEMP = "临时代办"
ROLE_RETURNED = "原检验员（补考接岗）"
ROLE_INSPECTOR = "检验员"
ROLE_SUPERVISOR = "质控主管"


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def key_of(value: Any) -> str:
    """身份/项目归一化键：去空白、忽略大小写。"""
    return str(value or "").strip().casefold()


def pick(raw: dict[str, Any], keys: tuple[str, ...], default: Any = "") -> Any:
    """按候选键名依次取值，支持中英文键与大小写不敏感匹配。"""
    for key in keys:
        if key in raw and raw[key] not in (None, ""):
            return raw[key]
    lowered = {str(k).casefold(): v for k, v in raw.items()}
    for key in keys:
        value = lowered.get(key.casefold())
        if value not in (None, ""):
            return value
    return default


def flatten_context(*sources: dict[str, Any] | None) -> dict[str, Any]:
    """把请求体里的扁平字段与 values/context/data 嵌套字段合并成一个上下文字典。

    优先级：后传入的源覆盖先传入的；嵌套字典内的字段作为该源的一部分。
    """
    merged: dict[str, Any] = {}
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key, value in source.items():
            if key in ("values", "context", "data", "payload", "body") and isinstance(value, dict):
                for nested_key, nested_value in value.items():
                    if nested_value not in (None, ""):
                        merged[nested_key] = nested_value
            elif value not in (None, ""):
                merged[key] = value
    return merged


def parse_ctx(raw: dict[str, Any]) -> dict[str, str]:
    """把任意命名的请求字段归一化为工作流内部使用的规范上下文字段。"""
    ctx: dict[str, str] = {
        "account": str(
            pick(
                raw,
                (
                    "检验员账号", "经办账号", "当前经办账号", "经办人账号", "代办账号",
                    "账号", "登录账号", "account", "operator_account", "handler_account",
                    "username", "user", "actor", "operator", "login", "x-operator",
                ),
                "",
            )
        ).strip(),
        "name": str(
            pick(
                raw,
                (
                    "检验员", "检验员姓名", "原检验员", "经办人", "经办人姓名", "当前经办人",
                    "代办人", "临时代办", "operator_name", "handler_name", "inspector_name",
                    "person_name", "user_name", "actor_name", "name",
                ),
                "",
            )
        ).strip(),
        "project": str(
            pick(
                raw,
                (
                    "质控项目", "qc项目", "项目", "质控项目名称", "qc_project",
                    "project", "project_name", "qcProject",
                ),
                "",
            )
        ).strip(),
        "credential_no": str(
            pick(
                raw,
                (
                    "凭据编号", "接岗凭据编号", "质控接岗凭据编号", "凭据号",
                    "credential_no", "credential_number", "credential_id", "credential",
                    "credentialNo",
                ),
                "",
            )
        ).strip(),
        "result": str(
            pick(
                raw,
                (
                    "签结结果", "提交结果", "检测结果", "质控结果", "现场结果",
                    "现场单结果", "结果", "result", "submit_result", "close_result", "findings",
                ),
                "",
            )
        ).strip(),
        "conclusion": str(
            pick(raw, ("签结结论", "判定结论", "考核结论", "结论", "conclusion", "verdict"), "")
        ).strip(),
        "role": str(
            pick(raw, ("经办角色", "角色", "身份", "role", "actor_role", "identity_role"), "")
        ).strip(),
        "supervisor": str(
            pick(
                raw,
                ("派发人", "质控主管", "主管", "派发人姓名", "supervisor", "dispatcher", "manager"),
                "",
            )
        ).strip(),
        "reason": str(
            pick(raw, ("交回原因", "退回原因", "原因", "备注说明", "备注", "remark", "reason", "note"), "")
        ).strip(),
        "title": str(pick(raw, ("任务标题", "现场单标题", "标题", "title", "task_title"), "")).strip(),
        "content": str(
            pick(raw, ("任务内容", "现场内容", "检查内容", "工作内容", "content", "task_content", "detail"), "")
        ).strip(),
        "ticket_no": str(
            pick(raw, ("现场单编号", "单据编号", "现场单号", "ticket_no", "ticket_number", "ticket_id", "ticket"), "")
        ).strip(),
        "ticket_type": str(
            pick(raw, ("单据类型", "现场单类型", "类型", "ticket_type", "kind", "type"), "现场单")
        ).strip(),
        "training_id": pick(
            raw, ("培训记录ID", "培训记录id", "training_id", "training_record_id", "record_id", "train_id"), ""
        ),
    }
    # 只给了结论类字段时，把结论作为结果内容兜底，避免签结缺少结果。
    if not ctx["result"] and ctx["conclusion"]:
        ctx["result"] = ctx["conclusion"]
    return ctx


def same_person(account_a: str, name_a: str, account_b: str, name_b: str) -> bool:
    if account_a and account_b and key_of(account_a) == key_of(account_b):
        return True
    if name_a and name_b and key_of(name_a) == key_of(name_b):
        return True
    # 允许账号与姓名交叉填写（例如一侧只给了姓名、另一侧给了账号字符串）。
    if account_a and name_b and key_of(account_a) == key_of(name_b):
        return True
    if name_a and account_b and key_of(name_a) == key_of(account_b):
        return True
    return False


def infer_role(ctx: dict[str, str], redeemed: bool) -> str:
    role = ctx.get("role", "")
    if role:
        if "代办" in role or "代理" in role or "temp" in role.casefold() or "agent" in role.casefold():
            return ROLE_TEMP
        if "主管" in role or "supervisor" in role.casefold():
            return ROLE_SUPERVISOR
        if "接岗" in role or "恢复" in role or "return" in role.casefold():
            return ROLE_RETURNED
        return role
    blob = f"{ctx.get('account', '')} {ctx.get('name', '')}".casefold()
    if "代办" in blob or "代理" in blob or "temp" in blob or "agent" in blob:
        return ROLE_TEMP
    if redeemed:
        return ROLE_RETURNED
    return ROLE_INSPECTOR


@contextmanager
def db_transaction() -> Iterator[sqlite3.Connection]:
    """与 Store.edit 相同的事务形态，但允许一次写入多张模块表。"""
    with closing(store.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        yield db


def read_module(db: sqlite3.Connection, module: str) -> list[dict[str, Any]]:
    return Store.read(db, module)


def write_module(db: sqlite3.Connection, module: str, rows: list[dict[str, Any]]) -> None:
    encoded = json.dumps(rows, ensure_ascii=False)
    db.execute(
        "INSERT INTO modules (name, records) VALUES (?, ?) "
        "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
        (module, encoded),
    )


def upsert_module_row(db: sqlite3.Connection, module: str, row: dict[str, Any]) -> None:
    """在当前事务内按 id 替换或追加一行，并持久化整张模块表。"""
    rows = read_module(db, module)
    for index, existing in enumerate(rows):
        if existing.get("id") == row.get("id"):
            rows[index] = row
            break
    else:
        rows.append(row)
    write_module(db, module, rows)


def next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1


def credential_code(cred_id: int) -> str:
    return f"QC-JG-{cred_id:04d}"


def ticket_code(ticket_id: int, ticket_type: str) -> str:
    prefix = "QC-DB" if "待办" in ticket_type or "检查" in ticket_type else "QC-XC"
    return f"{prefix}-{ticket_id:04d}"


def find_by_ref(rows: list[dict[str, Any]], ref: Any, code_fields: tuple[str, ...]) -> dict[str, Any] | None:
    if ref in (None, ""):
        return None
    text = str(ref).strip()
    if text.isdigit():
        match = next((row for row in rows if int(row.get("id", 0) or 0) == int(text)), None)
        if match:
            return match
    for field in code_fields:
        match = next(
            (row for row in rows if key_of(row.get(field, "")) == key_of(text)),
            None,
        )
        if match:
            return match
    # 宽松包含匹配，方便用编号片段查回。
    for field in code_fields:
        match = next(
            (row for row in rows if key_of(text) in key_of(row.get(field, ""))),
            None,
        )
        if match:
            return match
    return None


def append_log(row: dict[str, Any], action: str, operator: str, detail: str = "") -> None:
    logs = row.setdefault("操作日志", [])
    logs.append({"时间": now_text(), "动作": action, "操作人": operator or "系统", "说明": detail})
    row["updated_at"] = now_text()


def credential_public(row: dict[str, Any]) -> dict[str, Any]:
    """凭据记录同时携带中文规范字段与英文别名，便于不同调用方读取。"""
    return row


def ticket_public(row: dict[str, Any]) -> dict[str, Any]:
    return row


class QcWorkflowService:
    """质控接岗 + 现场单流转的领域服务（无状态，数据全部在 store）。"""

    # ---------- 查询 ----------

    def list_credentials(
        self,
        *,
        project: str | None = None,
        person: str | None = None,
        account: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = store.rows(CREDENTIAL_MODULE)
        result = list(rows)
        if project:
            result = [r for r in result if key_of(project) in key_of(r.get("质控项目", ""))]
        if person:
            result = [
                r
                for r in result
                if key_of(person) in key_of(r.get("检验员", ""))
                or key_of(person) in key_of(r.get("检验员账号", ""))
            ]
        if account:
            result = [r for r in result if key_of(account) == key_of(r.get("检验员账号", ""))]
        if status:
            result = [r for r in result if r.get("凭据状态") == status or r.get("status") == status]
        return result

    def get_credential(self, ref: Any) -> dict[str, Any] | None:
        return find_by_ref(
            store.rows(CREDENTIAL_MODULE),
            ref,
            ("凭据编号", "credential_no", "编号"),
        )

    def list_tickets(
        self,
        *,
        project: str | None = None,
        status: str | None = None,
        handler: str | None = None,
        ticket_no: str | None = None,
        ticket_type: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = store.rows(TICKET_MODULE)
        result = list(rows)
        if ticket_no:
            result = [r for r in result if key_of(ticket_no) in key_of(r.get("现场单编号", ""))]
        if project:
            result = [r for r in result if key_of(project) in key_of(r.get("质控项目", ""))]
        if status:
            result = [r for r in result if r.get("状态") == status or r.get("status") == status]
        if handler:
            result = [
                r
                for r in result
                if key_of(handler) in key_of(r.get("当前经办人", ""))
                or key_of(handler) in key_of(r.get("当前经办账号", ""))
                or key_of(handler) in key_of(r.get("真实经办人", ""))
            ]
        if ticket_type:
            result = [r for r in result if ticket_type in str(r.get("单据类型", ""))]
        return result

    def get_ticket(self, ref: Any) -> dict[str, Any] | None:
        return find_by_ref(
            store.rows(TICKET_MODULE),
            ref,
            ("现场单编号", "ticket_no", "编号"),
        )

    def board(self) -> dict[str, Any]:
        credentials = store.rows(CREDENTIAL_MODULE)
        tickets = store.rows(TICKET_MODULE)
        restored_todos = [
            {
                "凭据编号": c.get("凭据编号"),
                "检验员": c.get("检验员"),
                "检验员账号": c.get("检验员账号"),
                "质控项目": c.get("质控项目"),
                "凭据状态": c.get("凭据状态"),
                "恢复待办": True,
                "message": f"{c.get('检验员')} 已通过{c.get('质控项目')}补考接岗资格确认，"
                f"凭据 {c.get('凭据编号')} 待领取任务时核销",
            }
            for c in credentials
            if c.get("凭据状态") == CREDENTIAL_STATUS_ACTIVE
        ]
        handback_pending = [
            {
                "现场单编号": t.get("现场单编号"),
                "质控项目": t.get("质控项目"),
                "状态": t.get("状态"),
                "当前经办人": t.get("当前经办人"),
                "当前经办账号": t.get("当前经办账号"),
                "经办角色": t.get("经办角色"),
                "交回状态": t.get("交回状态"),
                "交回人": t.get("交回人"),
                "交回时间": t.get("交回时间"),
                "是否已交回": t.get("交回状态") == "已交回",
            }
            for t in tickets
            if t.get("状态") != TICKET_STATUS_CLOSED
        ]
        return {
            "credentials": credentials,
            "tickets": tickets,
            "restored_todos": restored_todos,
            "handback_pending": handback_pending,
            "summary": {
                "credential_total": len(credentials),
                "credential_active": sum(1 for c in credentials if c.get("凭据状态") == CREDENTIAL_STATUS_ACTIVE),
                "credential_used": sum(1 for c in credentials if c.get("凭据状态") == CREDENTIAL_STATUS_USED),
                "ticket_total": len(tickets),
                "ticket_open": sum(1 for t in tickets if t.get("状态") != TICKET_STATUS_CLOSED),
                "ticket_closed": sum(1 for t in tickets if t.get("状态") == TICKET_STATUS_CLOSED),
                "handed_back": sum(1 for t in tickets if t.get("交回状态") == "已交回"),
            },
        }

    # ---------- 补考合格确认 → 签发接岗凭据 + 通知质控 ----------

    def confirm_makeup(self, raw_ctx: dict[str, Any], training_id: Any = None) -> dict[str, Any]:
        ctx = parse_ctx(raw_ctx)
        if training_id in (None, ""):
            training_id = ctx.get("training_id") or None
        person = ctx["name"] or ctx["account"]
        project = ctx["project"]
        missing = [
            label
            for label, value in (("检验员（姓名或账号）", person), ("质控项目", project))
            if not value
        ]
        if missing:
            return {
                "ok": False,
                "message": "补考合格确认缺少必填信息：" + "、".join(missing) + "（需提供检验员与质控项目）",
                "credential": None,
                "training": None,
                "data": None,
            }

        person_key = key_of(ctx["account"] or ctx["name"])
        project_key = key_of(project)

        with db_transaction() as db:
            trainings = read_module(db, TRAINING_MODULE)
            credentials = read_module(db, CREDENTIAL_MODULE)

            training = None
            if training_id not in (None, ""):
                if str(training_id).isdigit():
                    training = next(
                        (t for t in trainings if int(t.get("id", 0) or 0) == int(training_id)),
                        None,
                    )
                else:
                    training = next(
                        (t for t in trainings if key_of(t.get("培训主题", "")) == key_of(training_id)),
                        None,
                    )
                if training is None:
                    return {
                        "ok": False,
                        "message": f"培训记录 {training_id} 不存在，无法确认补考合格",
                        "credential": None,
                        "training": None,
                        "data": None,
                    }

            # 幂等：同一培训记录 + 同一人 + 同一项目，或同一人 + 同一项目已有凭据，
            # 重复提交只回原凭据，绝不重复签发、绝不触碰已签结现场单。
            existing = None
            if training is not None:
                existing = next(
                    (
                        c
                        for c in credentials
                        if c.get("培训记录ID") == training.get("id")
                        and key_of(c.get("质控项目", "")) == project_key
                        and (
                            key_of(c.get("检验员账号", "")) == person_key
                            or key_of(c.get("检验员", "")) == person_key
                        )
                    ),
                    None,
                )
            if existing is None:
                existing = next(
                    (
                        c
                        for c in credentials
                        if key_of(c.get("质控项目", "")) == project_key
                        and (
                            key_of(c.get("检验员账号", "")) == person_key
                            or key_of(c.get("检验员", "")) == person_key
                            or (ctx["account"] and key_of(c.get("检验员账号", "")) == key_of(ctx["account"]))
                        )
                    ),
                    None,
                )

            if existing is not None:
                # 重复确认：不做任何写入，原样返回。
                return {
                    "ok": True,
                    "message": (
                        f"补考合格确认已受理：{existing.get('检验员')} 的质控接岗凭据 "
                        f"{existing.get('凭据编号')} 已存在（重复提交不重复签发，原签结记录保持不变）"
                    ),
                    "credential": existing,
                    "training": training,
                    "data": {
                        "credential": existing,
                        "credential_no": existing.get("凭据编号"),
                        "idempotent": True,
                        "notice": self._qc_notice(existing),
                    },
                }

            cred_id = next_id(credentials)
            code = credential_code(cred_id)
            now = now_text()
            credential = {
                "id": cred_id,
                "凭据编号": code,
                "credential_no": code,
                "检验员": ctx["name"] or ctx["account"],
                "person_name": ctx["name"] or ctx["account"],
                "检验员账号": ctx["account"] or ctx["name"],
                "account": ctx["account"] or ctx["name"],
                "质控项目": project,
                "project": project,
                "培训记录ID": training.get("id") if training else None,
                "training_id": training.get("id") if training else None,
                "培训主题": training.get("培训主题", "") if training else "",
                "补考结论": "补考合格",
                "exam_result": "补考合格",
                "凭据状态": CREDENTIAL_STATUS_ACTIVE,
                "status": CREDENTIAL_STATUS_ACTIVE,
                "状态": CREDENTIAL_STATUS_ACTIVE,
                "签发时间": now,
                "issued_at": now,
                "确认次数": 1,
                "核销现场单编号": None,
                "redeemed_ticket_no": None,
                "核销时间": None,
                "redeemed_at": None,
                "核销经办账号": None,
                "备注说明": (
                    f"确认{ctx['name'] or ctx['account']}「{project}」补考接岗资格，"
                    f"通知质量控制恢复原质控工作待办"
                ),
            }
            credentials.append(credential)
            write_module(db, CREDENTIAL_MODULE, credentials)

            if training is not None:
                training["status"] = "考核通过"
                training["pending"] = False
                training["abnormal"] = False
                training["补考状态"] = "补考合格"
                training["补考结论"] = "补考合格"
                training["接岗凭据编号"] = code
                training["质控项目资格"] = project
                training["补考确认时间"] = now
                history = training.setdefault("补考确认记录", [])
                history.append(
                    {
                        "时间": now,
                        "动作": "补考合格确认",
                        "检验员": credential["检验员"],
                        "账号": credential["检验员账号"],
                        "质控项目": project,
                        "凭据编号": code,
                    }
                )
                write_module(db, TRAINING_MODULE, trainings)

            return {
                "ok": True,
                "message": (
                    f"补考合格确认完成：已为 {credential['检验员']} 签发「{project}」质控接岗凭据 {code}，"
                    f"质量控制已收到通知，该合格人员恢复原质控工作待办"
                ),
                "credential": credential,
                "training": training,
                "data": {
                    "credential": credential,
                    "credential_no": code,
                    "idempotent": False,
                    "notice": self._qc_notice(credential),
                    "restored_todo": {
                        "凭据编号": code,
                        "检验员": credential["检验员"],
                        "质控项目": project,
                        "恢复待办": True,
                    },
                },
            }

    @staticmethod
    def _qc_notice(credential: dict[str, Any]) -> dict[str, Any]:
        return {
            "to_module": "quality_control",
            "type": "qc_post_return_credential",
            "凭据编号": credential.get("凭据编号"),
            "检验员": credential.get("检验员"),
            "质控项目": credential.get("质控项目"),
            "message": "补考接岗资格已确认，质控域已登记接岗凭据并恢复待办",
        }

    # ---------- 现场单 / 待办检查 ----------

    def create_ticket(self, raw_ctx: dict[str, Any]) -> dict[str, Any]:
        ctx = parse_ctx(raw_ctx)
        project = ctx["project"]
        if not project:
            return {
                "ok": False,
                "message": "登记现场单缺少必填信息：质控项目（需提供质控项目）",
                "ticket": None,
                "data": None,
            }
        ticket_type = ctx["ticket_type"] or "现场单"
        with db_transaction() as db:
            tickets = read_module(db, TICKET_MODULE)
            ticket_id = next_id(tickets)
            code = ticket_code(ticket_id, ticket_type)
            now = now_text()
            supervisor = ctx["supervisor"] or ctx["name"] or "质控主管"
            ticket = {
                "id": ticket_id,
                "现场单编号": code,
                "ticket_no": code,
                "单据类型": ticket_type,
                "ticket_type": ticket_type,
                "质控项目": project,
                "project": project,
                "任务标题": ctx["title"] or f"{project}质控现场检查单",
                "任务内容": ctx["content"] or "",
                "状态": TICKET_STATUS_PENDING,
                "status": TICKET_STATUS_PENDING,
                "派发人": supervisor,
                "dispatcher": supervisor,
                "派发人账号": ctx.get("account", "") if ctx.get("role") and "主管" in ctx.get("role", "") else "",
                "派发时间": now,
                "当前经办账号": None,
                "handler_account": None,
                "当前经办人": None,
                "handler_name": None,
                "经办角色": None,
                "handler_role": None,
                "领取时间": None,
                "claimed_at": None,
                "提交结果": "",
                "submit_result": "",
                "提交时间": None,
                "submitted_at": None,
                "签结结果": "",
                "close_result": "",
                "签结结论": "",
                "conclusion": "",
                "签结人": None,
                "closed_by": None,
                "签结账号": None,
                "签结时间": None,
                "closed_at": None,
                "真实经办人": None,
                "real_handler_name": None,
                "真实经办账号": None,
                "real_handler_account": None,
                "真实经办角色": None,
                "关联凭据编号": None,
                "credential_no": None,
                "交回状态": "未交回",
                "handback_status": "未交回",
                "交回人": None,
                "handed_back_by": None,
                "交回账号": None,
                "交回时间": None,
                "handed_back_at": None,
                "交回原因": "",
                "前经办人记录": [],
                "操作日志": [],
                "备注说明": ctx["reason"] or "",
                "created_at": now,
                "updated_at": now,
            }
            append_log(ticket, "派发登记", supervisor, f"创建{ticket_type} {code}（{project}）")
            tickets.append(ticket)
            write_module(db, TICKET_MODULE, tickets)
            return {
                "ok": True,
                "message": f"{ticket_type} {code} 已派发，等待经办领取（质控项目：{project}）",
                "ticket": ticket,
                "data": {"ticket": ticket, "ticket_no": code},
            }

    def create_credential_direct(self, values: dict[str, Any]) -> dict[str, Any]:
        """供通用 /api/qc_credential 登记入口使用：允许直接登记凭据（测试造数）。"""
        ctx = parse_ctx(values)
        project = ctx["project"] or str(pick(values, ("质控项目", "project"), "")).strip()
        person = ctx["name"] or ctx["account"] or str(pick(values, ("检验员", "检验员姓名"), "")).strip()
        if not project or not person:
            return {"ok": False, "message": "登记质控接岗凭据缺少必填字段：检验员、质控项目", "credential": None}
        with db_transaction() as db:
            credentials = read_module(db, CREDENTIAL_MODULE)
            provided_no = str(pick(values, ("凭据编号", "credential_no"), "")).strip()
            if provided_no and find_by_ref(credentials, provided_no, ("凭据编号", "credential_no")):
                return {
                    "ok": True,
                    "message": f"凭据 {provided_no} 已存在",
                    "credential": self.get_credential(provided_no),
                    "idempotent": True,
                }
            cred_id = next_id(credentials)
            code = provided_no or credential_code(cred_id)
            now = now_text()
            status = str(pick(values, ("凭据状态", "status"), CREDENTIAL_STATUS_ACTIVE)).strip() or CREDENTIAL_STATUS_ACTIVE
            credential = {
                "id": cred_id,
                "凭据编号": code,
                "credential_no": code,
                "检验员": person,
                "person_name": person,
                "检验员账号": ctx["account"] or str(pick(values, ("检验员账号", "账号", "account"), "")).strip(),
                "account": ctx["account"],
                "质控项目": project,
                "project": project,
                "培训记录ID": values.get("培训记录ID") or values.get("training_id"),
                "培训主题": str(pick(values, ("培训主题",), "")),
                "补考结论": str(pick(values, ("补考结论", "考核结果", "exam_result"), "补考合格")),
                "凭据状态": status if status in (CREDENTIAL_STATUS_ACTIVE, CREDENTIAL_STATUS_USED) else CREDENTIAL_STATUS_ACTIVE,
                "status": status,
                "状态": status,
                "签发时间": str(pick(values, ("签发时间",), now)),
                "issued_at": now,
                "确认次数": 1,
                "核销现场单编号": values.get("核销现场单编号"),
                "核销时间": values.get("核销时间"),
                "核销经办账号": values.get("核销经办账号"),
                "备注说明": str(pick(values, ("备注说明", "备注", "remark"), "")),
            }
            credentials.append(credential)
            write_module(db, CREDENTIAL_MODULE, credentials)
            return {"ok": True, "message": f"质控接岗凭据 {code} 已登记", "credential": credential}

    # ---------- 现场单动作分派 ----------

    def perform_ticket_action(self, ref: Any, action: str, raw_ctx: dict[str, Any]) -> dict[str, Any]:
        canonical = TICKET_ACTION_MAP.get(str(action or "").strip().casefold())
        if canonical is None:
            return {
                "ok": False,
                "message": f"动作「{action}」不属于质控现场单可执行范围（领取任务/提交/签结/交回/派发）",
                "ticket": None,
                "data": None,
            }
        handler = getattr(self, f"_ticket_{canonical}")
        return handler(ref, parse_ctx(raw_ctx), raw_ctx)

    def _actor_label(self, ctx: dict[str, str]) -> str:
        return ctx["name"] or ctx["account"] or "未知账号"

    def _load_ticket_tx(self, db: sqlite3.Connection, ref: Any) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        tickets = read_module(db, TICKET_MODULE)
        return tickets, find_by_ref(tickets, ref, ("现场单编号", "ticket_no", "编号"))

    def _resolve_credential_for_claim(
        self,
        db: sqlite3.Connection,
        ctx: dict[str, str],
        ticket: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str | None]:
        """领取时核销关联凭据。返回 (凭据, 错误消息)；无凭据时返回 (None, None)。"""
        credentials = read_module(db, CREDENTIAL_MODULE)
        project = ticket.get("质控项目", "")
        explicit_no = ctx["credential_no"] or ticket.get("关联凭据编号") or ""
        if explicit_no:
            cred = find_by_ref(credentials, explicit_no, ("凭据编号", "credential_no", "编号"))
            if cred is None:
                return None, f"接岗凭据 {explicit_no} 不存在，无法核销"
            if cred.get("凭据状态") == CREDENTIAL_STATUS_USED:
                return None, f"接岗凭据 {cred.get('凭据编号')} 已核销（关联 {cred.get('核销现场单编号')}），不能重复使用"
            if key_of(cred.get("质控项目", "")) != key_of(project):
                return None, (
                    f"接岗凭据 {cred.get('凭据编号')} 属于质控项目「{cred.get('质控项目')}」，"
                    f"与本现场单项目「{project}」不一致：不同质控项目的培训资格分开认定，不能跨项目领单"
                )
            if ctx["account"] or ctx["name"]:
                if not same_person(
                    cred.get("检验员账号", ""), cred.get("检验员", ""),
                    ctx["account"], ctx["name"],
                ):
                    return None, (
                        f"接岗凭据 {cred.get('凭据编号')} 属于 {cred.get('检验员')}，"
                        f"与领取人 {self._actor_label(ctx)} 不一致"
                    )
            return cred, None

        # 未显式给凭据：若领取人正好是某张本项目待核销凭据的本人，则自动关联核销。
        if ctx["account"] or ctx["name"]:
            for cred in credentials:
                if cred.get("凭据状态") != CREDENTIAL_STATUS_ACTIVE:
                    continue
                if key_of(cred.get("质控项目", "")) != key_of(project):
                    continue
                if same_person(
                    cred.get("检验员账号", ""), cred.get("检验员", ""),
                    ctx["account"], ctx["name"],
                ):
                    return cred, None
        return None, None

    def _ticket_claim(self, ref: Any, ctx: dict[str, str], raw: dict[str, Any]) -> dict[str, Any]:
        with db_transaction() as db:
            tickets, ticket = self._load_ticket_tx(db, ref)
            if ticket is None:
                return {"ok": False, "message": f"现场单 {ref} 不存在或已归档", "ticket": None, "data": None}
            code = ticket.get("现场单编号")
            if ticket.get("状态") == TICKET_STATUS_CLOSED:
                return {
                    "ok": False,
                    "message": f"现场单 {code} 已签结，真实经办人与结果已冻结，不能再领取",
                    "ticket": ticket,
                    "data": {"ticket": ticket},
                }
            if not (ctx["account"] or ctx["name"]):
                return {
                    "ok": False,
                    "message": "领取任务必须提供经办账号或姓名（两人用各自账号操作；可通过请求体 account/name 或 X-Operator 头传递）",
                    "ticket": ticket,
                    "data": {"ticket": ticket},
                }
            actor_account = ctx["account"]
            actor_name = ctx["name"]
            current_account = ticket.get("当前经办账号") or ""
            current_name = ticket.get("当前经办人") or ""
            if current_account or current_name:
                if same_person(current_account, current_name, actor_account, actor_name):
                    return {
                        "ok": True,
                        "message": f"现场单 {code} 已由 {current_name or current_account} 领取（重复领取幂等）",
                        "ticket": ticket,
                        "credential": None,
                        "data": {"ticket": ticket, "idempotent": True},
                    }
                return {
                    "ok": False,
                    "message": (
                        f"现场单 {code} 已有当前经办 {current_name or current_account}"
                        f"（{ticket.get('经办角色', '')}）；同一未结现场单只可有一个当前经办，"
                        f"资格恢复不会使原检验员与临时代办同时获得提交权"
                    ),
                    "ticket": ticket,
                    "data": {"ticket": ticket},
                }

            credential, cred_error = self._resolve_credential_for_claim(db, ctx, ticket)
            if cred_error:
                return {"ok": False, "message": cred_error, "ticket": ticket, "data": {"ticket": ticket}}

            now = now_text()
            role = infer_role(ctx, redeemed=credential is not None)
            # 核销接岗凭据领取的人就是补考合格恢复的原检验员，统一角色口径，
            # 调用方即使只传「原检验员」也规范化为带接岗标记的角色。
            if credential is not None and role not in (ROLE_TEMP, ROLE_SUPERVISOR):
                role = ROLE_RETURNED
            ticket["状态"] = TICKET_STATUS_PROCESSING
            ticket["status"] = TICKET_STATUS_PROCESSING
            ticket["当前经办账号"] = actor_account or actor_name
            ticket["handler_account"] = actor_account or actor_name
            ticket["当前经办人"] = actor_name or actor_account
            ticket["handler_name"] = actor_name or actor_account
            ticket["经办角色"] = role
            ticket["handler_role"] = role
            ticket["领取时间"] = now
            ticket["claimed_at"] = now
            if credential is not None:
                credential["凭据状态"] = CREDENTIAL_STATUS_USED
                credential["status"] = CREDENTIAL_STATUS_USED
                credential["状态"] = CREDENTIAL_STATUS_USED
                credential["核销现场单编号"] = code
                credential["redeemed_ticket_no"] = code
                credential["核销时间"] = now
                credential["redeemed_at"] = now
                credential["核销经办账号"] = actor_account or actor_name
                ticket["关联凭据编号"] = credential.get("凭据编号")
                ticket["credential_no"] = credential.get("凭据编号")
                append_log(
                    ticket, "领取任务", actor_name or actor_account,
                    f"核销接岗凭据 {credential.get('凭据编号')}，角色：{role}",
                )
                upsert_module_row(db, CREDENTIAL_MODULE, credential)
            else:
                append_log(ticket, "领取任务", actor_name or actor_account, f"角色：{role}")
            upsert_module_row(db, TICKET_MODULE, ticket)
            return {
                "ok": True,
                "message": (
                    f"现场单 {code} 已由 {actor_name or actor_account}（{role}）领取"
                    + (f"，关联接岗凭据 {credential.get('凭据编号')} 已核销" if credential else "")
                ),
                "ticket": ticket,
                "credential": credential,
                "data": {"ticket": ticket, "credential": credential},
            }

    def _ticket_submit(self, ref: Any, ctx: dict[str, str], raw: dict[str, Any]) -> dict[str, Any]:
        with db_transaction() as db:
            tickets, ticket = self._load_ticket_tx(db, ref)
            if ticket is None:
                return {"ok": False, "message": f"现场单 {ref} 不存在或已归档", "ticket": None, "data": None}
            code = ticket.get("现场单编号")
            if ticket.get("状态") == TICKET_STATUS_CLOSED:
                return {
                    "ok": False,
                    "message": f"现场单 {code} 已签结，保留真实经办人与结果，不能再提交",
                    "ticket": ticket,
                    "data": {"ticket": ticket},
                }
            if not (ticket.get("当前经办账号") or ticket.get("当前经办人")):
                return {"ok": False, "message": f"现场单 {code} 尚未被领取，请先领取任务再提交", "ticket": ticket, "data": {"ticket": ticket}}
            if not same_person(
                ticket.get("当前经办账号", ""), ticket.get("当前经办人", ""),
                ctx["account"], ctx["name"],
            ):
                return {
                    "ok": False,
                    "message": (
                        f"只有当前经办 {ticket.get('当前经办人') or ticket.get('当前经办账号')} "
                        f"可以提交现场单 {code}，{self._actor_label(ctx)} 无独立提交权"
                    ),
                    "ticket": ticket,
                    "data": {"ticket": ticket},
                }
            result = ctx["result"]
            if not result:
                return {"ok": False, "message": "提交现场单缺少结果内容（签结结果/检测结果/结果）", "ticket": ticket, "data": {"ticket": ticket}}
            now = now_text()
            ticket["提交结果"] = result
            ticket["submit_result"] = result
            ticket["提交时间"] = now
            ticket["submitted_at"] = now
            ticket["状态"] = TICKET_STATUS_SUBMITTED
            ticket["status"] = TICKET_STATUS_SUBMITTED
            ticket.setdefault("结果记录", []).append({"时间": now, "提交人": self._actor_label(ctx), "结果": result})
            append_log(ticket, "提交结果", self._actor_label(ctx), result[:120])
            write_module(db, TICKET_MODULE, tickets)
            return {
                "ok": True,
                "message": f"现场单 {code} 结果已提交，等待签结",
                "ticket": ticket,
                "data": {"ticket": ticket},
            }

    def _ticket_close(self, ref: Any, ctx: dict[str, str], raw: dict[str, Any]) -> dict[str, Any]:
        with db_transaction() as db:
            tickets, ticket = self._load_ticket_tx(db, ref)
            if ticket is None:
                return {"ok": False, "message": f"现场单 {ref} 不存在或已归档", "ticket": None, "data": None}
            code = ticket.get("现场单编号")
            if ticket.get("状态") == TICKET_STATUS_CLOSED:
                # 重复签结：幂等返回原单，绝不覆盖真实经办人与结果。
                return {
                    "ok": True,
                    "message": (
                        f"现场单 {code} 已由 {ticket.get('真实经办人')} 签结，"
                        f"原经办人与签结结果保持不变（重复签结不变更原签结）"
                    ),
                    "ticket": ticket,
                    "credential": None,
                    "data": {"ticket": ticket, "idempotent": True},
                }
            if not (ticket.get("当前经办账号") or ticket.get("当前经办人")):
                return {"ok": False, "message": f"现场单 {code} 尚未被领取，不能签结", "ticket": ticket, "data": {"ticket": ticket}}
            if not same_person(
                ticket.get("当前经办账号", ""), ticket.get("当前经办人", ""),
                ctx["account"], ctx["name"],
            ):
                return {
                    "ok": False,
                    "message": (
                        f"现场单 {code} 的当前经办为 {ticket.get('当前经办人') or ticket.get('当前经办账号')}，"
                        f"签结只能由当前经办完成"
                    ),
                    "ticket": ticket,
                    "data": {"ticket": ticket},
                }
            result = ctx["result"] or ticket.get("提交结果", "")
            if not result:
                return {"ok": False, "message": "签结缺少结果内容（签结结果/检测结果/结果）", "ticket": ticket, "data": {"ticket": ticket}}
            now = now_text()
            handler_name = ticket.get("当前经办人") or ctx["name"] or ctx["account"]
            handler_account = ticket.get("当前经办账号") or ctx["account"] or ctx["name"]
            role = ticket.get("经办角色") or infer_role(ctx, bool(ticket.get("关联凭据编号")))
            ticket["状态"] = TICKET_STATUS_CLOSED
            ticket["status"] = TICKET_STATUS_CLOSED
            ticket["签结结果"] = result
            ticket["close_result"] = result
            ticket["签结结论"] = ctx["conclusion"] or ticket.get("签结结论", "")
            ticket["conclusion"] = ticket["签结结论"]
            ticket["签结人"] = handler_name
            ticket["closed_by"] = handler_name
            ticket["签结账号"] = handler_account
            ticket["签结时间"] = now
            ticket["closed_at"] = now
            # 冻结真实经办人与结果：此后任何确认/重复提交都不得改写。
            ticket["真实经办人"] = handler_name
            ticket["real_handler_name"] = handler_name
            ticket["真实经办账号"] = handler_account
            ticket["real_handler_account"] = handler_account
            ticket["真实经办角色"] = role
            append_log(
                ticket, "签结", handler_name,
                f"签结结果：{result[:120]}；真实经办人冻结为 {handler_name}（{role}）",
            )
            write_module(db, TICKET_MODULE, tickets)
            return {
                "ok": True,
                "message": f"现场单 {code} 已由 {handler_name}（{role}）签结，真实经办人与结果已保留",
                "ticket": ticket,
                "data": {"ticket": ticket},
            }

    def _ticket_handback(self, ref: Any, ctx: dict[str, str], raw: dict[str, Any]) -> dict[str, Any]:
        with db_transaction() as db:
            tickets, ticket = self._load_ticket_tx(db, ref)
            if ticket is None:
                return {"ok": False, "message": f"现场单 {ref} 不存在或已归档", "ticket": None, "data": None}
            code = ticket.get("现场单编号")
            if ticket.get("状态") == TICKET_STATUS_CLOSED:
                return {"ok": False, "message": f"现场单 {code} 已签结，无需交回", "ticket": ticket, "data": {"ticket": ticket}}
            if not (ticket.get("当前经办账号") or ticket.get("当前经办人")):
                return {"ok": False, "message": f"现场单 {code} 当前没有经办，无需交回", "ticket": ticket, "data": {"ticket": ticket}}
            if not same_person(
                ticket.get("当前经办账号", ""), ticket.get("当前经办人", ""),
                ctx["account"], ctx["name"],
            ):
                return {
                    "ok": False,
                    "message": f"只有当前经办 {ticket.get('当前经办人') or ticket.get('当前经办账号')} 可以交回现场单 {code}",
                    "ticket": ticket,
                    "data": {"ticket": ticket},
                }
            now = now_text()
            prev = {
                "账号": ticket.get("当前经办账号"),
                "姓名": ticket.get("当前经办人"),
                "角色": ticket.get("经办角色"),
                "领取时间": ticket.get("领取时间"),
                "交回时间": now,
                "交回原因": ctx["reason"],
            }
            ticket.setdefault("前经办人记录", []).append(prev)
            ticket["交回状态"] = "已交回"
            ticket["handback_status"] = "已交回"
            ticket["交回人"] = ticket.get("当前经办人")
            ticket["handed_back_by"] = ticket.get("当前经办人")
            ticket["交回账号"] = ticket.get("当前经办账号")
            ticket["交回时间"] = now
            ticket["handed_back_at"] = now
            ticket["交回原因"] = ctx["reason"]
            append_log(ticket, "交回", self._actor_label(ctx), ctx["reason"] or "未签结，交回质控主管")
            # 释放唯一当前经办，单据回到待领取池；历史经办人保留在原单上供主管查看。
            ticket["状态"] = TICKET_STATUS_PENDING
            ticket["status"] = TICKET_STATUS_PENDING
            ticket["当前经办账号"] = None
            ticket["handler_account"] = None
            ticket["当前经办人"] = None
            ticket["handler_name"] = None
            ticket["经办角色"] = None
            ticket["handler_role"] = None
            write_module(db, TICKET_MODULE, tickets)
            return {
                "ok": True,
                "message": f"现场单 {code} 的代办 {prev['姓名']} 已交回，单据回到待领取池，质控主管可在原单查看交回记录",
                "ticket": ticket,
                "data": {"ticket": ticket},
            }

    def _ticket_dispatch(self, ref: Any, ctx: dict[str, str], raw: dict[str, Any]) -> dict[str, Any]:
        """主管对已存在单据继续派发（如交回后重新派发待办检查）。"""
        with db_transaction() as db:
            tickets, ticket = self._load_ticket_tx(db, ref)
            if ticket is None:
                return {"ok": False, "message": f"现场单 {ref} 不存在或已归档", "ticket": None, "data": None}
            code = ticket.get("现场单编号")
            if ticket.get("状态") == TICKET_STATUS_CLOSED:
                return {"ok": False, "message": f"现场单 {code} 已签结，不能重新派发", "ticket": ticket, "data": {"ticket": ticket}}
            now = now_text()
            supervisor = ctx["supervisor"] or self._actor_label(ctx) or ROLE_SUPERVISOR
            ticket["状态"] = TICKET_STATUS_PENDING
            ticket["status"] = TICKET_STATUS_PENDING
            ticket["当前经办账号"] = None
            ticket["handler_account"] = None
            ticket["当前经办人"] = None
            ticket["handler_name"] = None
            ticket["经办角色"] = None
            ticket["handler_role"] = None
            ticket["派发人"] = supervisor
            ticket["派发时间"] = now
            append_log(ticket, "派发待办", supervisor, ctx["content"] or ctx["reason"] or "质控主管继续派发待办检查")
            write_module(db, TICKET_MODULE, tickets)
            return {"ok": True, "message": f"现场单 {code} 已由 {supervisor} 重新派发，等待领取", "ticket": ticket, "data": {"ticket": ticket}}

    # ---------- 凭据直接核销（通用凭据模块动作） ----------

    def redeem_credential(self, ref: Any, raw_ctx: dict[str, Any]) -> dict[str, Any]:
        ctx = parse_ctx(raw_ctx)
        with db_transaction() as db:
            credentials = read_module(db, CREDENTIAL_MODULE)
            cred = find_by_ref(credentials, ref, ("凭据编号", "credential_no", "编号"))
            if cred is None:
                return {"ok": False, "message": f"接岗凭据 {ref} 不存在", "credential": None, "data": None}
            if cred.get("凭据状态") == CREDENTIAL_STATUS_USED:
                return {
                    "ok": True,
                    "message": f"凭据 {cred.get('凭据编号')} 已核销（关联 {cred.get('核销现场单编号')}）",
                    "credential": cred,
                    "data": {"credential": cred, "idempotent": True},
                }
            ticket_ref = ctx["ticket_no"] or ctx.get("credential_no", "")
            ticket = None
            if ticket_ref:
                tickets = read_module(db, TICKET_MODULE)
                ticket = find_by_ref(tickets, ticket_ref, ("现场单编号", "ticket_no", "编号"))
            now = now_text()
            cred["凭据状态"] = CREDENTIAL_STATUS_USED
            cred["status"] = CREDENTIAL_STATUS_USED
            cred["状态"] = CREDENTIAL_STATUS_USED
            cred["核销时间"] = now
            cred["redeemed_at"] = now
            cred["核销经办账号"] = ctx["account"] or ctx["name"]
            if ticket is not None:
                cred["核销现场单编号"] = ticket.get("现场单编号")
                cred["redeemed_ticket_no"] = ticket.get("现场单编号")
                ticket["关联凭据编号"] = cred.get("凭据编号")
                ticket["credential_no"] = cred.get("凭据编号")
                upsert_module_row(db, TICKET_MODULE, ticket)
            upsert_module_row(db, CREDENTIAL_MODULE, cred)
            return {"ok": True, "message": f"接岗凭据 {cred.get('凭据编号')} 已核销", "credential": cred, "data": {"credential": cred, "ticket": ticket}}


qc_workflow = QcWorkflowService()

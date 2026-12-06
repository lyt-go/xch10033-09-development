"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。

质控接岗工作流路由必须排在通用资源路由之前注册，
这样 /api/quality_control/tickets 等固定子路径不会被 /api/{module}/{entry_id}
这类动态路径抢先匹配。
"""
from __future__ import annotations

from app.routers import qc_workflow, resource

ROUTERS = [qc_workflow, resource]

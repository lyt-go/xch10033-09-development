# 土壤污染详查数据系统

环境工程师、采样员和数据分析师共同管理农用地和建设用地土壤污染详查，记录样品检测结果和风险分级，核验修复效果后按地块编制污染管控方案。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 地块登记 | `plot_register` | 地块档案 | 地块编号、地块位置、地块类型 |
| 采样布点 | `sample_point` | 采样点位 | 关联地块、点位编号、经纬度 |
| 样品流转 | `sample_dispatch` | 流转档案 | 采样点位、样品编号、样品类型 |
| 检测结果 | `detect_result` | 检测报告 | 样品编号、检测项目、分析方法 |
| 风险分级 | `risk_grade` | 分级结果 | 关联地块、污染物种类、污染程度 |
| 修复方案 | `remedy_plan` | 方案文档 | 关联地块、修复目标、修复技术 |
| 修复进展 | `remedy_progress` | 实施记录 | 关联方案、施工阶段、完成进度 |
| 效果评估 | `effect_assess` | 评估报告 | 关联方案、评估指标、修复前值 |
| 管控措施 | `control_measure` | 管控档案 | 关联地块、管控类型、管控范围 |
| 监测井管理 | `monitor_well` | 监测井档案 | 井位编号、关联地块、井深 |
| 地下水检测 | `groundwater_test` | 地下水数据 | 关联监测井、检测项目、检出值 |
| 农用地安全 | `agriculture_safe` | 安全利用 | 关联地块、农作物、超标元素 |
| 技术评审 | `tech_review` | 评审档案 | 评审项目、评审专家、评审意见 |
| 企业监管 | `enterprise_super` | 监管档案 | 企业名称、所属行业、监管地块 |
| 信息公开 | `public_disclose` | 公开档案 | 公开事项、公开内容、公开渠道 |
| 数据汇总 | `data_summary` | 汇总报表 | 汇总范围、时间周期、详查地块 |
| 质量控制 | `quality_control` | 质控记录 | 质控项目、质控措施、平行样 |
| 技术培训 | `training_record` | 培训记录 | 培训主题、培训对象、培训讲师 |
| 质控现场单 | `qc_field_ticket` | 现场单/待办检查 | 现场单编号、质控项目、当前经办、签结结果 |
| 质控接岗凭据 | `qc_credential` | 接岗凭据 | 凭据编号、检验员、质控项目、核销状态 |

## 质控补考接岗工作流

技术培训的「安排补考」把培训记录置为`需补考`；补考通过后在技术培训记录上执行
**补考合格确认**（动作名兼容 `确认补考合格`、`确认补考接岗资格` 等），
后端按「检验员 + 质控项目」签发一张**质控接岗凭据**并通知质量控制，
合格人员据此恢复原质控工作待办。资格按质控项目严格分开：另一科的凭据
不能领取本项目现场单。

现场单生命周期：`待领取 → 处理中（领取即确定唯一当前经办）→ 待签结（提交结果）→ 已签结`，
未签结单据可由当前经办`交回`回到待领取池并保留前经办记录。关键约束：

- 领取任务时核销与「检验员 + 质控项目」匹配的未使用凭据（显式传 `凭据编号`
  或由账号/姓名自动匹配）；凭据一经核销不可复用，跨项目/跨人核销被拒绝。
- 同一未结现场单只允许一个当前经办；他人领取或提交返回 `ok:false`，
  资格恢复不会让原检验员与临时代办同时获得提交权。
- 签结后真实经办人与签结结果冻结；重复签结幂等返回原单，重复提交补考确认
  幂等返回同一凭据，均不改写已签结记录。
- 质控主管可通过看板查看恢复待办、每张未结单的代办交回状态，并继续派发
  待办检查；已签结第一单与另一科目任务均可按各自编号查回。

接口除统一资源路由外，还提供语义化端点（多组路径别名等价）：

```text
POST /api/training_record/{id}/actions   {"action":"补考合格确认","检验员":"…","检验员账号":"…","质控项目":"…"}
POST /api/qc-workflow/confirm-makeup     补考合格确认（body 可带 training_id）
GET  /api/qc-workflow/board               主管看板（凭据/单据/恢复待办/交回状态）
POST /api/qc-workflow/tickets             派发现场单（也可 POST /api/qc_field_ticket）
POST /api/qc-workflow/dispatch            派发「待办检查」
GET  /api/qc-workflow/tickets/{编号或id}  按编号查回现场单（含操作日志/前经办）
POST /api/qc-workflow/tickets/{编号}/claim    领取（body 带 account/name/credential_no）
POST /api/qc-workflow/tickets/{编号}/submit  提交结果（仅当前经办）
POST /api/qc-workflow/tickets/{编号}/close    签结（冻结真实经办人与结果）
POST /api/qc-workflow/tickets/{编号}/handback 交回（仅当前经办）
GET  /api/qc-workflow/credentials         接岗凭据列表
```

`/api/qc`、`/api/quality-control` 前缀以及 `/api/quality_control/tickets/...`、
`/api/training_record/{id}/makeup-confirm` 为等价别名；账号身份也可通过
`X-Operator` / `X-Account` / `X-Operator-Name` 请求头传递。前端入口为
侧边栏「质控接岗工作台」（`/qc-workflow`），技术培训页的「补考合格确认」
按钮会弹出上下文收集框。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

<template>
  <section class="page qc-workflow" data-testid="qc-workflow-page">
    <header class="page-head">
      <div>
        <h2>质量控制 · 接岗现场工作台</h2>
        <p class="page-desc">
          补考合格确认签发「质控接岗凭据」，领取现场单时按质控项目核销；
          同一未结现场单只有一个当前经办，已签结单据保留真实经办人与结果。
        </p>
      </div>
      <div class="page-actions">
        <RouterLink class="btn" to="/quality_control">返回质量控制台账</RouterLink>
        <RouterLink class="btn" to="/training_record">技术培训</RouterLink>
        <button class="btn primary" data-testid="qc-refresh" type="button" @click="refresh">刷新工作台</button>
      </div>
    </header>

    <div v-if="banner" class="banner" :class="banner.ok ? 'banner-ok' : 'banner-err'" data-testid="qc-banner">
      {{ banner.text }}
    </div>

    <!-- 当前账号身份：两人用各自账号操作 -->
    <form class="identity-bar" data-testid="qc-identity-bar" @submit.prevent>
      <span class="identity-title">当前账号身份</span>
      <label v-for="preset in presets" :key="preset.key" class="identity-preset">
        <input type="radio" name="qc-identity" :value="preset.key" v-model="identityKey" @change="applyPreset(preset.key)" />
        {{ preset.label }}
      </label>
      <label class="identity-field"><span>姓名/经办人</span><input v-model="identityName" data-testid="qc-identity-name" /></label>
      <label class="identity-field"><span>账号</span><input v-model="identityAccount" data-testid="qc-identity-account" /></label>
      <label class="identity-field identity-cred">
        <span>领取时使用的接岗凭据编号（可留空自动匹配）</span>
        <input v-model="credentialNo" placeholder="QC-JG-0001" data-testid="qc-credential-no" />
      </label>
    </form>

    <div class="stat-row">
      <article class="stat-card"><span class="stat-label">现场单总数</span><strong class="stat-value">{{ summary.ticket_total ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">未结现场单</span><strong class="stat-value">{{ summary.ticket_open ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">已签结</span><strong class="stat-value">{{ summary.ticket_closed ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">待核销凭据</span><strong class="stat-value">{{ summary.credential_active ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">已交回待处理</span><strong class="stat-value">{{ summary.handed_back ?? 0 }}</strong></article>
    </div>

    <div class="grid-two">
      <!-- 补考合格确认 -->
      <section class="panel" data-testid="qc-confirm-panel">
        <h3>① 提交原检验员补考合格确认</h3>
        <p class="panel-hint">确认后由技术培训动作通知质量控制，按「检验员 + 质控项目」签发接岗凭据。</p>
        <form class="stack-form" @submit.prevent="submitConfirm">
          <label class="create-field">
            <span>关联培训记录（可选择技术培训记录）</span>
            <select v-model="trainingId" data-testid="qc-confirm-training">
              <option value="">不关联培训记录</option>
              <option v-for="t in trainings" :key="String(t.id)" :value="t.id">
                #{{ t.id }} {{ t['培训主题'] }}（{{ t.status }}）
              </option>
            </select>
          </label>
          <div class="form-row">
            <label class="create-field"><span>原检验员姓名 *</span><input v-model="confirmInspector" data-testid="qc-confirm-inspector" required /></label>
            <label class="create-field"><span>检验员账号 *</span><input v-model="confirmAccount" data-testid="qc-confirm-account" required /></label>
          </div>
          <label class="create-field">
            <span>质控项目（资格按项目分开认定）*</span>
            <input v-model="confirmProject" placeholder="例如：有机污染物GC分析-土壤农药残留质控项目" data-testid="qc-confirm-project" required />
          </label>
          <div class="page-actions">
            <button class="btn" type="button" @click="fillIdentityAsInspector">带入当前身份</button>
            <button class="btn primary" data-testid="qc-confirm-submit" type="submit" :disabled="busy === 'confirm'">
              {{ busy === 'confirm' ? '提交中…' : '提交补考合格确认' }}
            </button>
          </div>
        </form>
      </section>

      <!-- 主管派发 -->
      <section class="panel" data-testid="qc-dispatch-panel">
        <h3>② 质控主管派发待办检查 / 现场单</h3>
        <p class="panel-hint">派发后单据进入「待领取」池；临时代办可领取同一项目的多张现场单。</p>
        <form class="stack-form" @submit.prevent="submitCreate">
          <div class="form-row">
            <label class="create-field"><span>单据类型</span>
              <select v-model="newType" data-testid="qc-create-type">
                <option value="现场单">现场单</option>
                <option value="待办检查">待办检查</option>
              </select>
            </label>
            <label class="create-field"><span>质控项目 *</span><input v-model="newProject" data-testid="qc-create-project" required /></label>
          </div>
          <label class="create-field"><span>任务标题 *</span><input v-model="newTitle" data-testid="qc-create-title" required /></label>
          <label class="create-field"><span>任务内容</span><input v-model="newContent" data-testid="qc-create-content" /></label>
          <div class="page-actions">
            <button class="btn primary" data-testid="qc-create-submit" type="submit" :disabled="busy === 'create'">
              {{ busy === 'create' ? '派发中…' : '派发单据' }}
            </button>
          </div>
        </form>
      </section>
    </div>

    <!-- 恢复待办 / 交回看板提示 -->
    <section v-if="restoredTodos.length || handbackPending.length" class="panel">
      <h3>③ 主管待办视图</h3>
      <div class="todo-columns">
        <div>
          <h4>合格人员恢复待办（凭据待核销）</h4>
          <ul class="todo-list" data-testid="qc-restored-todos">
            <li v-for="todo in restoredTodos" :key="todo['凭据编号']">
              <code>{{ todo['凭据编号'] }}</code>
              {{ todo['检验员'] }} · {{ todo['质控项目'] }}
            </li>
            <li v-if="!restoredTodos.length" class="muted">暂无</li>
          </ul>
        </div>
        <div>
          <h4>未签结现场单的代办交回状态</h4>
          <ul class="todo-list" data-testid="qc-handback-list">
            <li v-for="item in handbackPending" :key="item['现场单编号']">
              <code>{{ item['现场单编号'] }}</code>
              {{ item['质控项目'] }} · 当前经办：{{ item['当前经办人'] || '（待领取）' }}
              <span class="badge" :class="item['是否已交回'] ? 'badge-ok' : 'badge-warn'">
                {{ item['是否已交回'] ? `已交回（${item['交回人']} ${item['交回时间'] || ''}）` : '尚未交回' }}
              </span>
            </li>
          </ul>
        </div>
      </div>
    </section>

    <!-- 现场单列表 -->
    <section class="panel" data-testid="qc-ticket-panel">
      <h3>④ 质控现场单（按编号可查回）</h3>
      <div class="table-scroll">
        <table class="data-table qc-ticket-table">
          <thead>
            <tr>
              <th>现场单编号</th><th>类型</th><th>质控项目</th><th>任务标题</th><th>状态</th>
              <th>当前经办 / 角色</th><th>交回</th><th>结果与签结</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="ticket in tickets" :key="String(ticket.id)">
              <tr :data-testid="`qc-ticket-row-${ticket['现场单编号']}`" :data-status="ticket.status">
                <td><button class="link" type="button" @click="toggleDetail(ticket['现场单编号'])">{{ ticket['现场单编号'] }}</button></td>
                <td>{{ ticket['单据类型'] }}</td>
                <td class="cell-project">{{ ticket['质控项目'] }}</td>
                <td>{{ ticket['任务标题'] }}</td>
                <td><span class="badge" :class="statusBadgeClass(ticket.status)">{{ ticket.status }}</span></td>
                <td>
                  <template v-if="ticket['当前经办人']">
                    {{ ticket['当前经办人'] }}<br /><span class="muted">{{ ticket['经办角色'] }}（{{ ticket['当前经办账号'] }}）</span>
                  </template>
                  <span v-else class="muted">待领取</span>
                </td>
                <td>
                  <span v-if="ticket['交回状态'] === '已交回'" class="badge badge-ok">已交回</span>
                  <span v-else class="muted">—</span>
                </td>
                <td class="cell-result">
                  <div v-if="ticket.status === '已签结'">
                    <strong>{{ ticket['真实经办人'] }}</strong> 签结：{{ ticket['签结结果'] }}
                    <div class="muted">{{ ticket['签结时间'] }}</div>
                  </div>
                  <div v-else-if="ticket['提交结果']">已提交：{{ ticket['提交结果'] }}</div>
                  <span v-else class="muted">—</span>
                </td>
                <td class="row-actions qc-actions">
                  <button v-if="ticket.status !== '已签结' && !ticket['当前经办账号']"
                    class="link" type="button" :data-testid="`qc-claim-${ticket['现场单编号']}`"
                    :disabled="busy === `claim-${ticket['现场单编号']}`"
                    @click="doClaim(ticket)">领取任务</button>
                  <template v-if="isHandler(ticket) && ticket.status !== '已签结'">
                    <input v-model="resultDraft[ticket['现场单编号']]" class="inline-input"
                      :placeholder="ticket['提交结果'] ? '修改/填写结果' : '填写现场结果'"
                      :data-testid="`qc-result-${ticket['现场单编号']}`" />
                    <button class="link" type="button" :data-testid="`qc-submit-${ticket['现场单编号']}`"
                      :disabled="busy === `submit-${ticket['现场单编号']}`" @click="doSubmit(ticket)">提交</button>
                    <button class="link" type="button" :data-testid="`qc-close-${ticket['现场单编号']}`"
                      :disabled="busy === `close-${ticket['现场单编号']}`" @click="doClose(ticket)">签结</button>
                    <button class="link danger" type="button" :data-testid="`qc-handback-${ticket['现场单编号']}`"
                      :disabled="busy === `handback-${ticket['现场单编号']}`" @click="doHandback(ticket)">交回</button>
                  </template>
                  <button class="link" type="button" :data-testid="`qc-detail-${ticket['现场单编号']}`"
                    @click="toggleDetail(ticket['现场单编号'])">日志</button>
                </td>
              </tr>
              <tr v-if="expanded[ticket['现场单编号']]" class="detail-row">
                <td colspan="9">
                  <div class="detail-box" :data-testid="`qc-detail-box-${ticket['现场单编号']}`">
                    <p><strong>关联凭据：</strong>{{ ticket['关联凭据编号'] || '无（代办先期领取或未核销凭据）' }}</p>
                    <p v-if="ticket['前经办人记录']?.length">
                      <strong>前经办人 / 交回记录：</strong>
                      <span v-for="(prev, i) in ticket['前经办人记录']" :key="i" class="prev-handler">
                        {{ prev['姓名'] }}（{{ prev['角色'] }}）领取于 {{ prev['领取时间'] }}，交回于 {{ prev['交回时间'] }}；原因：{{ prev['交回原因'] || '—' }}
                      </span>
                    </p>
                    <p><strong>操作日志：</strong></p>
                    <ul class="log-list">
                      <li v-for="(log, i) in ticket['操作日志'] || []" :key="i">
                        <span class="muted">{{ log['时间'] }}</span> · {{ log['动作'] }} · {{ log['操作人'] }} · {{ log['说明'] }}
                      </li>
                    </ul>
                  </div>
                </td>
              </tr>
            </template>
            <tr v-if="!tickets.length"><td colspan="9" class="empty-state">暂无现场单，可在上方派发</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 接岗凭据 -->
    <section class="panel" data-testid="qc-credential-panel">
      <h3>⑤ 质控接岗凭据（领取任务时核销）</h3>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr><th>凭据编号</th><th>检验员</th><th>账号</th><th>质控项目</th><th>状态</th><th>签发时间</th><th>核销现场单</th><th>核销时间</th></tr>
          </thead>
          <tbody>
            <tr v-for="cred in credentials" :key="String(cred.id)" :data-testid="`qc-cred-row-${cred['凭据编号']}`">
              <td><code>{{ cred['凭据编号'] }}</code></td>
              <td>{{ cred['检验员'] }}</td>
              <td>{{ cred['检验员账号'] }}</td>
              <td class="cell-project">{{ cred['质控项目'] }}</td>
              <td><span class="badge" :class="cred['凭据状态'] === '已核销' ? 'badge-ok' : 'badge-warn'">{{ cred['凭据状态'] }}</span></td>
              <td>{{ cred['签发时间'] }}</td>
              <td>{{ cred['核销现场单编号'] || '—' }}</td>
              <td>{{ cred['核销时间'] || '—' }}</td>
            </tr>
            <tr v-if="!credentials.length"><td colspan="8" class="empty-state">暂无接岗凭据，提交补考合格确认后自动签发</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <footer class="page-foot">
      <span>数据来自后端 /api/qc-workflow 与统一资源接口</span>
      <span v-if="busy" class="muted">处理中…</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'

import {
  confirmMakeup,
  createTicket,
  listTrainingRecords,
  loadBoard,
  ticketAction,
  type WorkflowOutcome,
  type WorkflowRow,
} from '@/api/qc-workflow'

type Preset = { key: string; label: string; name: string; account: string; role: string }

const presets: Preset[] = [
  { key: 'inspector', label: '原检验员', name: '林知远', account: 'linzhiyuan', role: '原检验员' },
  { key: 'temp', label: '临时代办', name: '赵代办', account: 'zhaodaiban', role: '临时代办' },
  { key: 'supervisor', label: '质控主管', name: '周主管', account: 'zhouzhuguan', role: '质控主管' },
]

const identityKey = ref('inspector')
const identityName = ref(presets[0].name)
const identityAccount = ref(presets[0].account)
const identityRole = ref(presets[0].role)
const credentialNo = ref('')

const credentials = ref<WorkflowRow[]>([])
const tickets = ref<WorkflowRow[]>([])
const board = ref<WorkflowRow>({ restored_todos: [], handback_pending: [] })
const summary = ref<Record<string, number>>({})
const trainings = ref<WorkflowRow[]>([])

const restoredTodos = computed<WorkflowRow[]>(() => (board.value.restored_todos as WorkflowRow[] | undefined) ?? [])
const handbackPending = computed<WorkflowRow[]>(() => (board.value.handback_pending as WorkflowRow[] | undefined) ?? [])

const trainingId = ref<number | string>('')
const confirmInspector = ref('')
const confirmAccount = ref('')
const confirmProject = ref('')

const newType = ref('现场单')
const newProject = ref('')
const newTitle = ref('')
const newContent = ref('')

const resultDraft = ref<Record<string, string>>({})
const expanded = ref<Record<string, boolean>>({})
const banner = ref<{ ok: boolean; text: string } | null>(null)
const busy = ref('')

function applyPreset(key: string) {
  const preset = presets.find((item) => item.key === key)
  if (!preset) return
  identityName.value = preset.name
  identityAccount.value = preset.account
  identityRole.value = preset.role
}

function fillIdentityAsInspector() {
  confirmInspector.value = identityName.value
  confirmAccount.value = identityAccount.value
}

function actorBody(extra: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    account: identityAccount.value,
    name: identityName.value,
    operator: identityAccount.value,
    operator_name: identityName.value,
    role: identityRole.value,
    ...extra,
  }
}

async function refresh() {
  try {
    const data = await loadBoard()
    credentials.value = data.credentials
    tickets.value = data.tickets
    board.value = data
    summary.value = data.summary
  } catch (error) {
    banner.value = { ok: false, text: error instanceof Error ? error.message : '工作台数据读取失败' }
  }
}

async function loadTrainings() {
  try {
    const result = await listTrainingRecords()
    trainings.value = result.items
  } catch {
    trainings.value = []
  }
}

function showOutcome(outcome: WorkflowOutcome) {
  banner.value = { ok: outcome.ok, text: outcome.message }
}

async function runWithBusy(key: string, task: () => Promise<WorkflowOutcome>): Promise<WorkflowOutcome | null> {
  busy.value = key
  try {
    const outcome = await task()
    showOutcome(outcome)
    if (outcome.ok) await refresh()
    return outcome
  } catch (error) {
    banner.value = { ok: false, text: error instanceof Error ? error.message : '请求失败' }
    return null
  } finally {
    busy.value = ''
  }
}

async function submitConfirm() {
  if (!confirmInspector.value.trim() || !confirmProject.value.trim()) {
    banner.value = { ok: false, text: '请填写原检验员姓名/账号与质控项目' }
    return
  }
  await runWithBusy('confirm', () =>
    confirmMakeup({
      training_id: trainingId.value ? Number(trainingId.value) : undefined,
      检验员: confirmInspector.value.trim(),
      检验员账号: confirmAccount.value.trim(),
      质控项目: confirmProject.value.trim(),
    }),
  )
}

async function submitCreate() {
  if (!newProject.value.trim() || !newTitle.value.trim()) {
    banner.value = { ok: false, text: '请填写质控项目与任务标题' }
    return
  }
  await runWithBusy('create', () =>
    createTicket({
      质控项目: newProject.value.trim(),
      任务标题: newTitle.value.trim(),
      单据类型: newType.value,
      任务内容: newContent.value.trim(),
      派发人: identityName.value,
      account: identityAccount.value,
      role: '质控主管',
    }),
  )
  newTitle.value = ''
  newContent.value = ''
}

function ticketNo(ticket: WorkflowRow): string {
  return String(ticket['现场单编号'])
}

function isHandler(ticket: WorkflowRow): boolean {
  return Boolean(
    (ticket['当前经办账号'] && ticket['当前经办账号'] === identityAccount.value)
      || (ticket['当前经办人'] && ticket['当前经办人'] === identityName.value),
  )
}

function toggleDetail(no: string) {
  expanded.value[no] = !expanded.value[no]
}

function statusBadgeClass(status: string): string {
  if (status === '已签结') return 'badge-ok'
  if (status === '待领取') return 'badge-pool'
  return 'badge-warn'
}

async function doClaim(ticket: WorkflowRow) {
  const no = ticketNo(ticket)
  await runWithBusy(`claim-${no}`, () =>
    ticketAction(no, 'claim', actorBody({ credential_no: credentialNo.value.trim() || undefined })),
  )
}

async function doSubmit(ticket: WorkflowRow) {
  const no = ticketNo(ticket)
  const result = (resultDraft.value[no] || '').trim()
  if (!result) {
    banner.value = { ok: false, text: `请先填写 ${no} 的提交结果` }
    return
  }
  await runWithBusy(`submit-${no}`, () => ticketAction(no, 'submit', actorBody({ result })))
}

async function doClose(ticket: WorkflowRow) {
  const no = ticketNo(ticket)
  const result = (resultDraft.value[no] || ticket['提交结果'] || '').trim()
  if (!result) {
    banner.value = { ok: false, text: `签结 ${no} 缺少结果内容` }
    return
  }
  await runWithBusy(`close-${no}`, () => ticketAction(no, 'close', actorBody({ result, 签结结论: result })))
}

async function doHandback(ticket: WorkflowRow) {
  const no = ticketNo(ticket)
  const reason = (resultDraft.value[`handback-${no}`] || '原检验员补考合格已接岗，代办交回现场单').trim()
  await runWithBusy(`handback-${no}`, () => ticketAction(no, 'handback', actorBody({ reason })))
}

onMounted(() => {
  void refresh()
  void loadTrainings()
})
</script>

<style scoped>
.qc-workflow .page-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.banner { border-radius: 8px; padding: 10px 14px; margin: 10px 0; font-size: 13px; border: 1px solid var(--border); }
.banner-ok { background: #eef7f0; border-color: #b7dfc2; color: #1d6b35; }
.banner-err { background: #fdf1f0; border-color: #f0c4c0; color: #b42318; }
.identity-bar { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 12px; margin-bottom: 12px; }
.identity-title { font-weight: 600; font-size: 13px; }
.identity-preset { display: flex; align-items: center; gap: 4px; font-size: 13px; white-space: nowrap; }
.identity-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.identity-field input { border: 1px solid var(--border); border-radius: 6px; padding: 6px 8px; font-size: 13px; min-width: 140px; }
.identity-cred { flex: 1; min-width: 220px; }
.identity-cred input { width: 100%; }
.grid-two { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 1100px) { .grid-two { grid-template-columns: 1fr; } }
.panel { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; margin-bottom: 14px; }
.panel h3 { margin: 0 0 6px; font-size: 15px; }
.panel h4 { margin: 8px 0; font-size: 13px; }
.panel-hint { margin: 0 0 10px; color: var(--muted); font-size: 12px; }
.stack-form { display: flex; flex-direction: column; gap: 4px; }
.form-row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.stack-form .create-field input, .stack-form .create-field select { width: 100%; }
.todo-columns { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
@media (max-width: 900px) { .todo-columns { grid-template-columns: 1fr; } }
.todo-list { margin: 0; padding-left: 18px; font-size: 13px; display: flex; flex-direction: column; gap: 6px; }
.todo-list code, .qc-credential-panel code { background: #f1f5f9; border-radius: 4px; padding: 1px 6px; font-size: 12px; }
.muted { color: var(--muted); font-size: 12px; }
.badge { display: inline-block; border-radius: 999px; padding: 1px 10px; font-size: 12px; white-space: nowrap; }
.badge-ok { background: #e7f6ec; color: #1d6b35; }
.badge-warn { background: #fff4e0; color: #9a5b06; }
.badge-pool { background: #e8effc; color: #1f4fb0; }
.qc-ticket-table .cell-project { max-width: 220px; }
.qc-ticket-table .cell-result { max-width: 260px; font-size: 12px; }
.qc-actions { flex-wrap: wrap; align-items: center; gap: 6px; }
.inline-input { width: 150px; border: 1px solid var(--border); border-radius: 6px; padding: 4px 8px; font-size: 12px; }
.link.danger { color: #b42318; }
.detail-row td { background: #fafbfc; }
.detail-box { padding: 8px 12px; font-size: 13px; }
.detail-box p { margin: 4px 0; }
.log-list { margin: 4px 0; padding-left: 20px; max-height: 180px; overflow-y: auto; }
.prev-handler { display: inline-block; margin-right: 12px; }
</style>

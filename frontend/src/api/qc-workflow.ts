/** 质控接岗工作流接口：补考合格确认、接岗凭据、现场单流转、主管看板。 */
import { request } from './client'

export type WorkflowRow = Record<string, any>

export type WorkflowOutcome = {
  ok: boolean
  message: string
  ticket?: WorkflowRow | null
  credential?: WorkflowRow | null
  training?: WorkflowRow | null
  data?: Record<string, any> | null
}

async function postJson<T = WorkflowOutcome>(path: string, body: Record<string, unknown>): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as T
}

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) throw new Error(`接口返回 ${response.status}`)
  return (await response.json()) as T
}

export function loadBoard(): Promise<{
  credentials: WorkflowRow[]
  tickets: WorkflowRow[]
  restored_todos: WorkflowRow[]
  handback_pending: WorkflowRow[]
  summary: Record<string, number>
}> {
  return getJson('/api/qc-workflow/board')
}

export function confirmMakeup(body: Record<string, unknown>): Promise<WorkflowOutcome> {
  return postJson('/api/qc-workflow/confirm-makeup', body)
}

export function createTicket(body: Record<string, unknown>): Promise<WorkflowOutcome> {
  return postJson('/api/qc-workflow/tickets', body)
}

export function dispatchCheck(body: Record<string, unknown>): Promise<WorkflowOutcome> {
  return postJson('/api/qc-workflow/dispatch', body)
}

export function ticketAction(
  ticketNo: string,
  action: 'claim' | 'submit' | 'close' | 'handback' | 'dispatch',
  body: Record<string, unknown>,
): Promise<WorkflowOutcome> {
  return postJson(`/api/qc-workflow/tickets/${encodeURIComponent(ticketNo)}/${action}`, body)
}

export function listTrainingRecords(): Promise<{ items: WorkflowRow[]; total: number }> {
  return getJson('/api/training_record?size=200')
}

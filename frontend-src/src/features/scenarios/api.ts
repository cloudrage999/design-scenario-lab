// Scenario Lab API (backend/app/scenarios/api.py). Types mirror what the server sends.
import { apiFetch } from '@/lib/api'

export type ScnStatus = 'draft' | 'in_review' | 'approved' | 'ready' | 'running' | 'passed' | 'failed' | 'cancelled' | 'archived'
export type RunStatus = 'queued' | 'running' | 'waiting' | 'passed' | 'failed' | 'error' | 'cancelled' | 'timed_out'
export type StepStatus = 'pending' | 'running' | 'waiting' | 'passed' | 'failed' | 'skipped' | 'inconclusive' | 'error' | 'timed_out' | 'cancelled'

export interface Assertion { id?: string; target: string; op: string; expected?: unknown; tolerance?: number; required?: boolean; label?: string; step?: string }
export interface Step {
  id: string; name: string; type: string; config: Record<string, unknown>; assertions: Assertion[]; timeout_s?: number
  retry?: { max_attempts: number; delay_s: number } | null; when?: Assertion | null; notes?: string
}
export interface Param { name: string; default?: unknown; description?: string; secret?: boolean }
export interface ScnDoc {
  description: string; category: string; tags: string[]; priority: string; preconditions: string[]; parameters: Param[]
  timeout_s: number; retry: { max_attempts: number; delay_s: number }; steps: Step[]; expected: Assertion[]
}
export interface Scenario {
  id: number; name: string; owner_id: number | null; owner_name: string | null; status: ScnStatus; current_version: number
  approved_version: number | null; category: string; tags: string[]; priority: string; lock_version: number; updated_at: string
  last_run_id?: string | null; last_run_status?: RunStatus | null; last_run_mode?: string | null; last_run_at?: string | null
}
export interface Version { scenario_id: number; version: number; doc: ScnDoc; sha256: string; author_id: number | null; author_name: string | null; note: string; frozen: boolean; created_at: string; updated_at: string }
export interface ScnEvent { id: number; action: string; from_status: string | null; to_status: string | null; version: number | null; username: string | null; comment: string; created_at: string }
export interface ScenarioDetail { scenario: Scenario; version: Version; can_edit: boolean; actions: string[]; can_run: boolean; can_dry_run: boolean; events: ScnEvent[] }
export interface StepField { name: string; label: string; kind: 'line' | 'text' | 'number' | 'choice' | 'json' | 'list'; options?: string[] }
export interface StepType { type: string; label: string; description: string; needs_person: boolean; default_timeout: number; fields: StepField[] }
export interface Meta { step_types: StepType[]; operators: { op: string; label: string; expected: string }[]; statuses: string[]; priorities: string[] }
export interface AssertionResult { id: string; target: string; op: string; expected: unknown; actual: unknown; required: boolean; status: string; reason: string; label?: string }
export interface RunStep {
  idx: number; step_id: string; name: string; type: string; config: Record<string, unknown>; status: StepStatus; attempts: number
  started_at: string | null; finished_at: string | null; duration_ms: number | null; output: Record<string, unknown> | null
  assertions: AssertionResult[]; error: string | null; decided_by: string | null; note: string | null; needs_person: boolean
}
export interface Run {
  id: string; scenario_id: number; version: number; sha256: string; mode: 'execute' | 'dry_run'; status: RunStatus; params: Record<string, unknown>
  started_by_name: string | null; created_at: string; started_at: string | null; finished_at: string | null
  summary: Partial<Record<string, number>>; expected: AssertionResult[]; error: string | null
}
export interface RunDetail { run: Run; scenario: { id: number; name: string }; steps: RunStep[]; can_cancel: boolean; can_decide: boolean }
export interface RunRow { id: string; version: number; mode: string; status: RunStatus; started_by_name: string | null; created_at: string; finished_at: string | null; summary: Partial<Record<string, number>>; error: string | null }
export interface Settings { allowed_hosts: string[]; max_concurrent_runs: number; verify_tls: boolean; run_retention_days: number }

const B = '/api/scenarios'
export const scn = {
  meta: () => apiFetch<Meta>(`${B}/meta`),
  list: (status = '', q = '') => apiFetch<{ scenarios: Scenario[] }>(`${B}?${new URLSearchParams({ ...(status ? { status } : {}), q })}`),
  get: (id: number) => apiFetch<ScenarioDetail>(`${B}/${id}`),
  create: (name: string, doc: Partial<ScnDoc>) => apiFetch<ScenarioDetail>(B, { method: 'POST', body: { name, doc } }),
  save: (id: number, name: string, doc: ScnDoc, lock_version: number, note = '') => apiFetch<ScenarioDetail>(`${B}/${id}`, { method: 'PUT', body: { name, doc, lock_version, note } }),
  act: (id: number, action: string, comment = '') => apiFetch<ScenarioDetail>(`${B}/${id}/actions/${action}`, { method: 'POST', body: { comment } }),
  duplicate: (id: number) => apiFetch<ScenarioDetail>(`${B}/${id}/duplicate`, { method: 'POST' }),
  versions: (id: number) => apiFetch<{ versions: Omit<Version, 'doc'>[] }>(`${B}/${id}/versions`),
  compareVersions: (id: number, a: number, b: number) => apiFetch<{ changes: { where: string; change: string; before: unknown; after: unknown }[] }>(`${B}/${id}/versions/compare?a=${a}&b=${b}`),
  start: (id: number, mode: 'execute' | 'dry_run', params: Record<string, unknown>) => apiFetch<RunDetail>(`${B}/${id}/runs`, { method: 'POST', body: { mode, params } }),
  runs: (id: number) => apiFetch<{ runs: RunRow[] }>(`${B}/${id}/runs`),
  run: (rid: string) => apiFetch<RunDetail>(`${B}/runs/${rid}`),
  cancel: (rid: string) => apiFetch<{ status: string }>(`${B}/runs/${rid}/cancel`, { method: 'POST' }),
  decide: (rid: string, idx: number, passed: boolean, note: string, observed: Record<string, unknown>) =>
    apiFetch<{ status: string }>(`${B}/runs/${rid}/steps/${idx}/decide`, { method: 'POST', body: { passed, note, observed } }),
  compareRuns: (a: string, b: string) => apiFetch<{ same_version: boolean; a: Pick<Run, 'id' | 'status' | 'version'>; b: Pick<Run, 'id' | 'status' | 'version'>; steps: { step_id: string; name: string; a: string | null; b: string | null; changed: boolean }[] }>(`${B}/runs/compare?a=${a}&b=${b}`),
  settings: () => apiFetch<Settings>(`${B}/settings/current`),
  saveSettings: (s: Partial<Settings>) => apiFetch<Settings>(`${B}/settings/current`, { method: 'PUT', body: s }),
}

export const FINAL_RUN: RunStatus[] = ['passed', 'failed', 'error', 'cancelled', 'timed_out']

export const TONE: Record<string, string> = {
  draft: 'bg-slate-100 text-slate-700', in_review: 'bg-amber-100 text-amber-800', approved: 'bg-sky-100 text-sky-800', ready: 'bg-indigo-100 text-indigo-800',
  running: 'bg-blue-100 text-blue-800', passed: 'bg-emerald-100 text-emerald-800', failed: 'bg-red-100 text-red-800', cancelled: 'bg-slate-200 text-slate-700',
  archived: 'bg-gray-200 text-gray-600', queued: 'bg-slate-100 text-slate-700', waiting: 'bg-violet-100 text-violet-800', error: 'bg-red-200 text-red-900',
  timed_out: 'bg-orange-100 text-orange-800', skipped: 'bg-slate-100 text-slate-600', inconclusive: 'bg-yellow-100 text-yellow-800', pending: 'bg-slate-50 text-slate-500',
}

export const ACTION_LABEL: Record<string, string> = {
  submit: 'Submit for review', request_changes: 'Request changes', approve: 'Approve', mark_ready: 'Make ready to run', archive: 'Archive', restore: 'Restore',
}

export function emptyDoc(): ScnDoc {
  return { description: '', category: '', tags: [], priority: 'normal', preconditions: [], parameters: [], timeout_s: 600,
    retry: { max_attempts: 1, delay_s: 5 }, steps: [], expected: [{ id: 'nofail', target: 'failed', op: 'eq', expected: 0, required: true }] }
}

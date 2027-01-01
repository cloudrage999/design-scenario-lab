// Scenario Lab: the library of scenarios, the designer, runs (live, with the person's decisions on manual steps), comparison,
// reports, and the administrators' settings. Starts with its bar like every tab.
import { lazyLoad } from '@/lib/lazyLoad'
import { Suspense, useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Ban, CheckCircle2, Copy, Download, FlaskConical, GitCompare, History, Library, Play, Plus, Search, Settings2, ShieldCheck, Workflow, XCircle } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { SubTabs, type SubTab } from '@/components/ui/SubTabs'
import { Empty, ErrorBox, Panel, Skeleton, ago, when } from '@/components/ui/kit'
import { apiDownload } from '@/lib/api'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/store/auth'
import { ACTION_LABEL, FINAL_RUN, TONE, emptyDoc, scn, type RunDetail, type ScnDoc, type ScenarioDetail } from './api'
import { TYPE_ICON } from './Designer'

const Designer = lazyLoad(() => import('./Designer').then((m) => ({ default: m.Designer })))
type Sub = 'library' | 'design' | 'runs' | 'settings'
const LS = 'scenariolab.selected'

export function Badge({ s, className, children }: { s: string; className?: string; children?: string }) {
  return <span className={cn('inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-bold', TONE[s] ?? 'bg-muted text-gray-700', className)}>{children ?? s.replace('_', ' ')}</span>
}

export function ScenarioLabTab({ active = true }: { active?: boolean }) {
  const isAdmin = useAuthStore((s) => s.role) === 'admin'
  const [sub, setSub] = useState<Sub>('library')
  const [sel, setSelRaw] = useState<number | null>(() => { try { const v = localStorage.getItem(LS); return v ? Number(v) : null } catch { return null } })
  const [runId, setRunId] = useState<string | null>(null)
  const setSel = (id: number | null) => { setSelRaw(id); setRunId(null); try { if (id) localStorage.setItem(LS, String(id)); else localStorage.removeItem(LS) } catch { /* private mode */ } }
  const meta = useQuery({ queryKey: ['scn', 'meta'], queryFn: scn.meta, staleTime: 300_000, enabled: active })
  const tabs: SubTab<Sub>[] = [
    { id: 'library', label: 'Scenarios', icon: Library },
    { id: 'design', label: 'Design', icon: Workflow },
    { id: 'runs', label: 'Runs', icon: History },
    ...(isAdmin ? [{ id: 'settings' as const, label: 'Settings', icon: Settings2 }] : []),
  ]
  return (
    <div className="space-y-4">
      <SubTabs id="scn" label="Scenario Lab sections" tabs={tabs} value={sub} onChange={setSub} />
      {sub === 'library' && <LibraryView active={active} onOpen={(id) => { setSel(id); setSub('design') }} />}
      {sub !== 'library' && sub !== 'settings' && !sel && (
        <div className="rounded-3xl border border-border bg-surface shadow-card"><Empty title="Choose a scenario first" action={<Button onClick={() => setSub('library')}>Open the scenarios</Button>} /></div>
      )}
      {sub === 'design' && sel && meta.data && <DesignView id={sel} meta={meta.data} onRun={(rid) => { setRunId(rid); setSub('runs') }} onOpen={(id) => setSel(id)} />}
      {sub === 'runs' && sel && <RunsView id={sel} runId={runId} setRunId={setRunId} active={active} />}
      {sub === 'settings' && isAdmin && <SettingsView />}
    </div>
  )
}

// ---- library ----------------------------------------------------------------------------------------------------------------
const TEMPLATE = (): Partial<ScnDoc> => ({
  ...emptyDoc(), category: 'smoke', description: 'Checks that the service answers and its main endpoint returns what we expect.',
  parameters: [{ name: 'base_url', default: 'https://service.example.com' }],
  steps: [
    { id: 'health', name: 'Service is up', type: 'health', config: { url: '${base_url}/health' }, assertions: [] },
    { id: 'api', name: 'Main endpoint', type: 'http', config: { method: 'GET', url: '${base_url}/api/items' }, assertions: [{ target: 'status', op: 'eq', expected: 200, required: true }, { target: 'duration_ms', op: 'lt', expected: 2000, required: true }] },
  ],
})

function LibraryView({ active, onOpen }: { active: boolean; onOpen: (id: number) => void }) {
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('')
  const [create, setCreate] = useState(false)
  const list = useQuery({ queryKey: ['scn', 'list', status, q], queryFn: () => scn.list(status, q), enabled: active, refetchInterval: active ? 10_000 : false })
  const rows = list.data?.scenarios ?? []
  return (
    <Panel title="Scenarios" icon={Library} tone="from-teal-500 to-cyan-500" sub="Draft → review by an administrator → approved → ready to run. Dry runs are possible at any time."
      actions={<Button size="sm" onClick={() => setCreate(true)}><Plus className="h-3.5 w-3.5" />New scenario</Button>}>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <label className="relative min-w-[220px] flex-1"><Search className="absolute start-2.5 top-2.5 h-4 w-4 text-gray-400" aria-hidden />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name or category" className="ps-8" aria-label="Search scenarios" /></label>
        <select value={status} onChange={(e) => setStatus(e.target.value)} className="h-9 rounded-xl border border-border bg-surface px-2 text-sm" aria-label="Status">
          <option value="">every status</option>{['draft', 'in_review', 'approved', 'ready', 'running', 'passed', 'failed', 'cancelled', 'archived'].map((s) => <option key={s} value={s}>{s.replace('_', ' ')}</option>)}
        </select>
      </div>
      {list.isLoading ? <Skeleton rows={3} /> : list.error ? <ErrorBox error={list.error} retry={() => list.refetch()} /> : rows.length === 0 ? (
        <Empty title={q || status ? 'No scenario matches' : 'No scenario yet'} action={<Button onClick={() => setCreate(true)}><Plus className="h-4 w-4" />Create the first one</Button>}>A scenario is a list of steps with the results you expect from each.</Empty>
      ) : (
        <div className="grid gap-3 md:grid-cols-2 2xl:grid-cols-3">
          {rows.map((s) => (
            <button key={s.id} type="button" onClick={() => onOpen(s.id)} className="hover-pop rounded-2xl border border-border bg-surface p-3 text-start shadow-sm transition hover:border-primary">
              <div className="flex items-start gap-2"><FlaskConical className="mt-0.5 h-4 w-4 shrink-0 text-teal-600" aria-hidden />
                <div className="min-w-0 flex-1"><div className="truncate font-extrabold text-gray-900">{s.name}</div>
                  <div className="truncate text-[11px] text-gray-500">{s.category || 'no category'} · {s.priority} · v{s.current_version}{s.approved_version ? ` (approved v${s.approved_version})` : ''} · {s.owner_name}</div></div>
                <Badge s={s.status} /></div>
              <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] text-gray-500">
                {s.tags.map((t) => <span key={t} className="rounded bg-muted px-1.5">{t}</span>)}
                <span className="ms-auto">{s.last_run_status ? <>last {s.last_run_mode === 'dry_run' ? 'dry ' : ''}run <Badge s={s.last_run_status} />{s.last_run_at ? ` ${ago(s.last_run_at)}` : ''}</> : 'never run'}</span>
              </div>
            </button>
          ))}
        </div>
      )}
      {create && <CreateDialog onClose={() => setCreate(false)} onDone={(id) => { setCreate(false); onOpen(id) }} />}
    </Panel>
  )
}

function CreateDialog({ onClose, onDone }: { onClose: () => void; onDone: (id: number) => void }) {
  const [name, setName] = useState('')
  const [tpl, setTpl] = useState<'blank' | 'http'>('http')
  const [busy, setBusy] = useState(false)
  const go = async () => {
    setBusy(true)
    try { const d = await scn.create(name.trim(), tpl === 'http' ? TEMPLATE() : emptyDoc()); toast.success('Scenario created'); onDone(d.scenario.id) } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader className="flex-col items-start gap-1"><DialogTitle>New scenario</DialogTitle><DialogDescription className="text-xs font-normal">It starts as a draft that only you and administrators can change.</DialogDescription></DialogHeader>
        <label className="block text-xs font-bold text-gray-600">Name<Input value={name} onChange={(e) => setName(e.target.value)} autoFocus maxLength={160} className="mt-1" /></label>
        <div className="mt-3 grid grid-cols-2 gap-2">
          {([['http', 'Service smoke test', 'a health check and an API call, ready to adapt'], ['blank', 'Empty', 'start from nothing']] as const).map(([k, t, d]) => (
            <button key={k} type="button" aria-pressed={tpl === k} onClick={() => setTpl(k)} className={cn('rounded-xl border-2 p-2.5 text-start', tpl === k ? 'border-primary bg-primary/10' : 'border-border')}>
              <div className="text-sm font-bold">{t}</div><div className="text-[11px] text-gray-500">{d}</div></button>
          ))}
        </div>
        <DialogFooter className="mt-3"><Button variant="ghost" onClick={onClose}>Cancel</Button><Button disabled={!name.trim() || busy} onClick={() => void go()}><Plus className="h-4 w-4" />Create</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// ---- design -------------------------------------------------------------------------------------------------------------------
function DesignView({ id, meta, onRun, onOpen }: { id: number; meta: NonNullable<Parameters<typeof Designer>[0]['meta']>; onRun: (rid: string) => void; onOpen: (id: number) => void }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['scn', 'one', id], queryFn: () => scn.get(id) })
  const [saving, setSaving] = useState(false)
  const [ask, setAsk] = useState<null | { action: string }>(null)
  const [runDlg, setRunDlg] = useState<null | 'execute' | 'dry_run'>(null)
  const [cmp, setCmp] = useState(false)
  if (q.isLoading) return <Skeleton rows={6} />
  if (q.error || !q.data) return <ErrorBox error={q.error} retry={() => q.refetch()} />
  const d: ScenarioDetail = q.data
  const sc = d.scenario
  const refresh = () => { void qc.invalidateQueries({ queryKey: ['scn'] }) }
  const save = async (name: string, doc: ScnDoc, note: string) => {
    setSaving(true)
    try { await scn.save(id, name, doc, sc.lock_version, note); toast.success(sc.status === 'draft' ? 'Draft saved' : `Saved as version ${sc.current_version + 1} (a new draft)`); refresh() }
    catch (e) { toast.error((e as Error).message) } finally { setSaving(false) }
  }
  const act = async (action: string, comment = '') => {
    try { await scn.act(id, action, comment); toast.success(ACTION_LABEL[action] ?? action); refresh(); setAsk(null) } catch (e) { toast.error((e as Error).message) }
  }
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-border bg-surface p-3 shadow-card">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2"><h2 className="truncate text-lg font-extrabold text-gray-900">{sc.name}</h2><Badge s={sc.status} /></div>
          <div className="text-[11px] text-gray-500">version {sc.current_version}{d.version.frozen ? ' (submitted, read-only)' : ''}{sc.approved_version ? ` · real runs use approved version ${sc.approved_version}` : ' · not approved yet'} · owner {sc.owner_name} · edited {ago(d.version.updated_at)} by {d.version.author_name}</div>
        </div>
        {d.actions.map((a) => (
          <Button key={a} size="sm" variant={a === 'approve' ? 'success' : a === 'archive' || a === 'request_changes' ? 'outline' : 'default'}
            onClick={() => (a === 'request_changes' || a === 'approve' ? setAsk({ action: a }) : void act(a))}>{a === 'approve' && <ShieldCheck className="h-3.5 w-3.5" />}{ACTION_LABEL[a] ?? a}</Button>
        ))}
        <Button size="sm" variant="outline" disabled={!d.can_dry_run} onClick={() => setRunDlg('dry_run')} title="Walk through every step without calling anything">Dry run</Button>
        <Button size="sm" disabled={!d.can_run} onClick={() => setRunDlg('execute')} title={d.can_run ? '' : 'An approved scenario made ready can run'}><Play className="h-3.5 w-3.5" />Run</Button>
        <Button size="sm" variant="ghost" onClick={() => setCmp(true)} disabled={sc.current_version < 2}><GitCompare className="h-3.5 w-3.5" />Versions</Button>
        <Button size="sm" variant="ghost" onClick={() => void scn.duplicate(id).then((x) => { toast.success('Copy created as a draft'); refresh(); onOpen(x.scenario.id) })}><Copy className="h-3.5 w-3.5" />Duplicate</Button>
      </div>
      {!d.can_edit && <div role="status" className="rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900">
        {sc.status === 'in_review' ? 'Being reviewed: it cannot change until an administrator approves it or asks for changes.' : sc.status === 'running' ? 'A run is in progress.' : sc.status === 'archived' ? 'Archived: restore it to change it.' : 'Only the owner or an administrator can change this scenario.'}</div>}
      {d.can_edit && sc.status !== 'draft' && <div role="status" className="rounded-xl border border-sky-300 bg-sky-50 px-3 py-2 text-xs text-sky-900">Saving a change starts version {sc.current_version + 1} as a new draft; approved version {sc.approved_version} stays as it is until the new one is approved.</div>}
      <Suspense fallback={<Skeleton rows={6} />}>
        <Designer name={sc.name} doc={d.version.doc} meta={meta} disabled={!d.can_edit} saving={saving} onSave={(n, doc, note) => void save(n, doc, note)} />
      </Suspense>
      <Panel title="History" icon={History} tone="from-slate-500 to-slate-600">
        <ul className="divide-y divide-border text-sm">
          {d.events.map((e) => (
            <li key={e.id} className="flex flex-wrap items-center gap-2 py-1.5">
              <b className="text-gray-900">{ACTION_LABEL[e.action] ?? e.action.replace(/_/g, ' ')}</b>{e.to_status && <Badge s={e.to_status} />}
              <span className="text-xs text-gray-500">v{e.version} · {e.username} · {when(e.created_at)}</span>{e.comment && <span className="w-full text-xs text-gray-700">“{e.comment}”</span>}
            </li>
          ))}
        </ul>
      </Panel>
      {ask && <AskDialog action={ask.action} onClose={() => setAsk(null)} onOk={(c) => void act(ask.action, c)} />}
      {runDlg && <RunDialog d={d} mode={runDlg} onClose={() => setRunDlg(null)} onStarted={(rid) => { setRunDlg(null); refresh(); onRun(rid) }} />}
      {cmp && <VersionsDialog id={id} current={sc.current_version} onClose={() => setCmp(false)} />}
    </div>
  )
}

function AskDialog({ action, onClose, onOk }: { action: string; onClose: () => void; onOk: (comment: string) => void }) {
  const [c, setC] = useState('')
  const need = action === 'request_changes'
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader><DialogTitle>{ACTION_LABEL[action]}</DialogTitle></DialogHeader>
        <label className="block text-xs font-bold text-gray-600">{need ? 'What should change?' : 'Comment (optional)'}<textarea rows={4} value={c} onChange={(e) => setC(e.target.value)} className="mt-1 w-full rounded-lg border border-border bg-surface p-2 text-sm" /></label>
        <DialogFooter className="mt-3"><Button variant="ghost" onClick={onClose}>Cancel</Button><Button disabled={need && !c.trim()} onClick={() => onOk(c)}>{ACTION_LABEL[action]}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function RunDialog({ d, mode, onClose, onStarted }: { d: ScenarioDetail; mode: 'execute' | 'dry_run'; onClose: () => void; onStarted: (rid: string) => void }) {
  const params = d.version.doc.parameters
  const [vals, setVals] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  const go = async () => {
    setBusy(true)
    const p: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(vals)) if (v !== '') p[k] = v
    try { const r = await scn.start(d.scenario.id, mode, p); toast.success(mode === 'dry_run' ? 'Dry run started' : 'Run started'); onStarted(r.run.id) } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader className="flex-col items-start gap-1"><DialogTitle>{mode === 'dry_run' ? 'Dry run' : 'Run'} “{d.scenario.name}”</DialogTitle>
          <DialogDescription className="text-xs font-normal">{mode === 'dry_run' ? 'Every step is checked and walked through; nothing is called and nobody is asked.' : `Approved version ${d.scenario.approved_version} runs now.`}</DialogDescription></DialogHeader>
        {d.version.doc.preconditions.length > 0 && <div className="rounded-xl border border-amber-300 bg-amber-50 p-2.5 text-xs text-amber-900"><b>Before you start</b><ul className="ms-4 list-disc">{d.version.doc.preconditions.map((p, i) => <li key={i}>{p}</li>)}</ul></div>}
        <div className="space-y-2">
          {params.map((p) => (
            <label key={p.name} className="block text-xs font-bold text-gray-600"><code>{p.name}</code>{p.secret ? ' (secret)' : ''}
              <Input type={p.secret ? 'password' : 'text'} value={vals[p.name] ?? ''} onChange={(e) => setVals((v) => ({ ...v, [p.name]: e.target.value }))} placeholder={p.secret ? 'required for a real run' : `default: ${p.default ?? '(none)'}`} className="mt-1" autoComplete="off" /></label>
          ))}
        </div>
        <DialogFooter className="mt-3"><Button variant="ghost" onClick={onClose}>Cancel</Button><Button disabled={busy} onClick={() => void go()}><Play className="h-4 w-4" />Start</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function VersionsDialog({ id, current, onClose }: { id: number; current: number; onClose: () => void }) {
  const [a, setA] = useState(Math.max(1, current - 1))
  const [b, setB] = useState(current)
  const q = useQuery({ queryKey: ['scn', 'vcmp', id, a, b], queryFn: () => scn.compareVersions(id, a, b), enabled: a !== b })
  const short = (v: unknown) => { const s = typeof v === 'string' ? v : JSON.stringify(v); return s && s.length > 160 ? s.slice(0, 160) + '…' : s }
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-3xl">
        <DialogHeader><DialogTitle>Compare versions</DialogTitle></DialogHeader>
        <div className="flex items-center gap-2 text-sm">version <select value={a} onChange={(e) => setA(Number(e.target.value))} className="rounded-lg border border-border bg-surface px-2 py-1">{Array.from({ length: current }, (_, i) => i + 1).map((v) => <option key={v}>{v}</option>)}</select>
          → <select value={b} onChange={(e) => setB(Number(e.target.value))} className="rounded-lg border border-border bg-surface px-2 py-1">{Array.from({ length: current }, (_, i) => i + 1).map((v) => <option key={v}>{v}</option>)}</select></div>
        <div className="max-h-[60vh] overflow-auto">
          {a === b ? <p className="py-4 text-sm text-gray-500">Pick two different versions.</p> : q.isLoading ? <Skeleton rows={3} /> : (q.data?.changes.length ?? 0) === 0 ? <p className="py-4 text-sm text-gray-500">No difference.</p> : (
            <table className="w-full text-xs"><thead><tr className="text-left text-gray-500"><th className="p-1.5">Where</th><th className="p-1.5">Change</th><th className="p-1.5">Before</th><th className="p-1.5">After</th></tr></thead>
              <tbody>{q.data?.changes.map((c, i) => <tr key={i} className="border-t border-border align-top"><td className="p-1.5 font-bold">{c.where}</td><td className="p-1.5">{c.change}</td><td className="p-1.5 font-mono text-red-700">{short(c.before)}</td><td className="p-1.5 font-mono text-emerald-700">{short(c.after)}</td></tr>)}</tbody></table>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}

// ---- runs ---------------------------------------------------------------------------------------------------------------------
function RunsView({ id, runId, setRunId, active }: { id: number; runId: string | null; setRunId: (r: string | null) => void; active: boolean }) {
  const runs = useQuery({ queryKey: ['scn', 'runs', id], queryFn: () => scn.runs(id), enabled: active, refetchInterval: active ? 4000 : false })
  const list = runs.data?.runs ?? []
  const [cmpWith, setCmpWith] = useState<string>('')
  useEffect(() => { if (!runId && list.length) setRunId(list[0].id) }, [list, runId, setRunId])
  return (
    <div className="grid gap-4 xl:grid-cols-[340px_1fr]">
      <Panel title="Runs" icon={History} tone="from-indigo-500 to-violet-500">
        {runs.isLoading ? <Skeleton rows={3} /> : list.length === 0 ? <p className="py-4 text-sm text-gray-500">No run yet. Start one from Design.</p> : (
          <ul className="space-y-1.5">
            {list.map((r) => (
              <li key={r.id}><button type="button" onClick={() => setRunId(r.id)} className={cn('w-full rounded-xl border p-2 text-start text-xs', r.id === runId ? 'border-primary bg-primary/5' : 'border-border hover:bg-muted/40')}>
                <div className="flex items-center gap-1.5"><Badge s={r.status} /><span className="font-mono text-gray-500">{r.id}</span><span className="ms-auto text-gray-500">{r.mode === 'dry_run' ? 'dry run' : `v${r.version}`}</span></div>
                <div className="mt-1 text-gray-500">{r.started_by_name} · {ago(r.created_at)} · {r.summary.steps != null ? `${r.summary.passed ?? 0}/${r.summary.steps} passed` : 'in progress'}</div>
              </button></li>
            ))}
          </ul>
        )}
      </Panel>
      <div className="min-w-0 space-y-4">
        {runId ? <RunDetailView rid={runId} active={active} others={list.filter((r) => r.id !== runId).map((r) => r.id)} cmpWith={cmpWith} setCmpWith={setCmpWith} /> : null}
      </div>
    </div>
  )
}

function RunDetailView({ rid, active, others, cmpWith, setCmpWith }: { rid: string; active: boolean; others: string[]; cmpWith: string; setCmpWith: (s: string) => void }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['scn', 'run', rid], queryFn: () => scn.run(rid), enabled: active,
    refetchInterval: (query) => (active && query.state.data && !FINAL_RUN.includes((query.state.data as RunDetail).run.status) ? 1500 : false) })
  const cmp = useQuery({ queryKey: ['scn', 'rcmp', rid, cmpWith], queryFn: () => scn.compareRuns(cmpWith, rid), enabled: !!cmpWith })
  if (q.isLoading) return <Skeleton rows={5} />
  if (q.error || !q.data) return <ErrorBox error={q.error} retry={() => q.refetch()} />
  const d = q.data
  const r = d.run
  const refresh = () => { void qc.invalidateQueries({ queryKey: ['scn'] }) }
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-border bg-surface p-3 shadow-card">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2"><h3 className="text-base font-extrabold text-gray-900">{d.scenario.name}</h3><Badge s={r.status} />{r.mode === 'dry_run' && <Badge s="skipped" className="!bg-slate-200">dry run</Badge>}</div>
          <div className="text-[11px] text-gray-500">run <span className="font-mono">{r.id}</span> · version {r.version} · {r.started_by_name} · {when(r.started_at ?? r.created_at)}{r.finished_at ? ` → ${when(r.finished_at)}` : ''}{r.error ? ` · ${r.error}` : ''}</div>
        </div>
        {d.can_cancel && <Button size="sm" variant="outline" onClick={() => void scn.cancel(rid).then(() => { toast.success('Cancelled'); refresh() }).catch((e) => toast.error(e.message))}><Ban className="h-3.5 w-3.5" />Cancel</Button>}
        {(['html', 'json', 'csv'] as const).map((f) => <Button key={f} size="sm" variant="ghost" onClick={() => void apiDownload(`/api/scenarios/runs/${rid}/report?fmt=${f}`, `scenario-run-${rid}.${f}`)}><Download className="h-3.5 w-3.5" />{f.toUpperCase()}</Button>)}
      </div>
      <div className="grid grid-cols-3 gap-2 sm:grid-cols-6">
        {(['passed', 'failed', 'skipped', 'inconclusive', 'error', 'timed_out'] as const).map((k) => (
          <div key={k} className={cn('rounded-xl border border-border px-3 py-2', (r.summary[k] ?? 0) > 0 && k !== 'passed' && k !== 'skipped' ? 'bg-red-50' : 'bg-surface')}>
            <div className="text-[10px] font-bold uppercase tracking-wide text-gray-500">{k.replace('_', ' ')}</div><div className="text-lg font-extrabold tabular-nums">{r.summary[k] ?? d.steps.filter((s) => s.status === k).length}</div></div>
        ))}
      </div>
      <Panel title="Steps" icon={Workflow} tone="from-violet-500 to-fuchsia-500">
        <ol className="space-y-2">
          {d.steps.map((s) => {
            const Icon = TYPE_ICON[s.type] ?? FlaskConical
            return (
              <li key={s.idx} className={cn('rounded-2xl border p-3', s.status === 'waiting' ? 'border-violet-400 bg-violet-50/40' : 'border-border')}>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="grid h-6 w-6 place-items-center rounded-full bg-muted text-[11px] font-black">{s.idx + 1}</span><Icon className="h-4 w-4 text-gray-500" aria-hidden />
                  <b className="text-sm text-gray-900">{s.name}</b><Badge s={s.status} />
                  <span className="ms-auto text-[11px] text-gray-500">{s.duration_ms != null ? `${Math.round(s.duration_ms)} ms` : ''}{s.attempts > 1 ? ` · ${s.attempts} attempts` : ''}{s.decided_by ? ` · decided by ${s.decided_by}` : ''}</span>
                </div>
                {s.error && <p className="mt-1 text-xs text-red-700">{s.error}</p>}
                {s.note && <p className="mt-1 text-xs text-gray-700">“{s.note}”</p>}
                {s.status === 'waiting' && d.can_decide && <Decide d={d} idx={s.idx} onDone={refresh} />}
                {s.assertions.length > 0 && (
                  <div className="mt-2 overflow-x-auto"><table className="w-full text-xs">
                    <thead><tr className="text-left text-[10px] uppercase tracking-wide text-gray-500"><th className="p-1">Check</th><th className="p-1">Expected</th><th className="p-1">Actual</th><th className="p-1">Result</th></tr></thead>
                    <tbody>{s.assertions.map((a) => (
                      <tr key={a.id} className="border-t border-border align-top"><td className="p-1 font-mono">{a.target || '(output)'} <span className="font-sans text-gray-500">{a.op}</span>{!a.required && <span className="ms-1 text-gray-400">(optional)</span>}</td>
                        <td className="p-1 font-mono">{JSON.stringify(a.expected)}</td><td className="max-w-[24rem] truncate p-1 font-mono" title={JSON.stringify(a.actual)}>{a.actual === null || a.actual === undefined ? '—' : JSON.stringify(a.actual)}</td>
                        <td className="p-1"><Badge s={a.status} /><div className="text-[11px] text-gray-500">{a.reason}</div></td></tr>
                    ))}</tbody></table></div>
                )}
              </li>
            )
          })}
        </ol>
        {r.expected.length > 0 && <div className="mt-3 rounded-xl border border-border p-2 text-xs"><b>Expected results of the run</b>
          <ul className="mt-1 space-y-0.5">{r.expected.map((a) => <li key={a.id} className="flex flex-wrap items-center gap-2"><Badge s={a.status} /><span className="font-mono">{a.target} {a.op} {JSON.stringify(a.expected)}</span><span className="text-gray-500">actual {JSON.stringify(a.actual)}</span></li>)}</ul></div>}
      </Panel>
      {others.length > 0 && (
        <Panel title="Compare with another run" icon={GitCompare} tone="from-sky-500 to-cyan-500">
          <select value={cmpWith} onChange={(e) => setCmpWith(e.target.value)} className="h-9 rounded-xl border border-border bg-surface px-2 text-sm" aria-label="Run to compare with">
            <option value="">choose a run…</option>{others.map((o) => <option key={o} value={o}>{o}</option>)}</select>
          {cmp.data && (
            <div className="mt-2 overflow-x-auto">
              {!cmp.data.same_version && <p className="mb-1 text-xs text-amber-700">The two runs used different versions of the scenario.</p>}
              <table className="w-full text-xs"><thead><tr className="text-left text-gray-500"><th className="p-1">Step</th><th className="p-1">{cmp.data.a.id}</th><th className="p-1">{cmp.data.b.id}</th></tr></thead>
                <tbody>{cmp.data.steps.map((s) => <tr key={s.step_id} className={cn('border-t border-border', s.changed && 'bg-amber-50')}><td className="p-1 font-bold">{s.name}</td><td className="p-1">{s.a ? <Badge s={s.a} /> : '—'}</td><td className="p-1">{s.b ? <Badge s={s.b} /> : '—'}</td></tr>)}</tbody></table>
            </div>
          )}
        </Panel>
      )}
    </>
  )
}

function Decide({ d, idx, onDone }: { d: RunDetail; idx: number; onDone: () => void }) {
  const step = d.steps[idx]
  const observe = useMemo(() => ((step.config.observe as string[]) ?? []), [step])
  const [obs, setObs] = useState<Record<string, string>>({})
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const go = async (passed: boolean) => {
    setBusy(true)
    const o: Record<string, unknown> = {}
    for (const k of observe) if (obs[k] !== undefined && obs[k] !== '') { const n = Number(obs[k]); o[k] = Number.isFinite(n) && obs[k].trim() !== '' ? n : obs[k] }
    try { await scn.decide(d.run.id, idx, passed, note, o); toast.success('Recorded; the run goes on'); onDone() } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <div className="mt-2 space-y-2 rounded-xl border border-violet-300 bg-surface p-3">
      <p className="text-sm font-bold text-gray-900">{String(step.config.instructions ?? step.config.question ?? 'Decide to continue')}</p>
      {observe.map((k) => <label key={k} className="block text-xs font-bold text-gray-600">{k}<Input value={obs[k] ?? ''} onChange={(e) => setObs((x) => ({ ...x, [k]: e.target.value }))} className="mt-1" /></label>)}
      <label className="block text-xs font-bold text-gray-600">Note<textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} className="mt-1 w-full rounded-lg border border-border bg-surface p-2 text-sm" /></label>
      <div className="flex gap-2"><Button variant="success" disabled={busy} onClick={() => void go(true)}><CheckCircle2 className="h-4 w-4" />Passed</Button><Button variant="outline" disabled={busy} onClick={() => void go(false)}><XCircle className="h-4 w-4 text-red-600" />Failed</Button></div>
    </div>
  )
}

// ---- settings -----------------------------------------------------------------------------------------------------------------
function SettingsView() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['scn', 'settings'], queryFn: scn.settings })
  const [hosts, setHosts] = useState<string | null>(null)
  if (!q.data) return <Skeleton rows={3} />
  const s = q.data
  const put = async (p: Parameters<typeof scn.saveSettings>[0]) => {
    try { await scn.saveSettings(p); toast.success('Saved'); setHosts(null); void qc.invalidateQueries({ queryKey: ['scn', 'settings'] }) } catch (e) { toast.error((e as Error).message) }
  }
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Panel title="Hosts scenarios may call" icon={ShieldCheck} tone="from-rose-500 to-pink-500" info="HTTP and health steps can only reach these hosts. Redirects are reported, never followed. Empty: no host at all.">
        <textarea rows={8} value={hosts ?? s.allowed_hosts.join('\n')} onChange={(e) => setHosts(e.target.value)} spellCheck={false} className="w-full rounded-xl border border-border bg-surface p-2 font-mono text-sm" placeholder={'api.example.com\nstatus.example.com:8443\n*.test.example.com'} aria-label="Allowed hosts" />
        <div className="mt-2 flex justify-end"><Button disabled={hosts === null} onClick={() => void put({ allowed_hosts: (hosts ?? '').split('\n').map((x) => x.trim()).filter(Boolean) })}>Save</Button></div>
      </Panel>
      <Panel title="Limits" icon={Settings2} tone="from-sky-500 to-indigo-500">
        <div className="space-y-3 text-sm">
          <label className="flex items-center justify-between gap-2">Runs at the same time (all backends)<select value={s.max_concurrent_runs} onChange={(e) => void put({ max_concurrent_runs: Number(e.target.value) })} className="h-9 rounded-xl border border-border bg-surface px-2">{[1, 2, 4, 8, 16].map((n) => <option key={n}>{n}</option>)}</select></label>
          <label className="flex items-center justify-between gap-2">Keep finished runs for<select value={s.run_retention_days} onChange={(e) => void put({ run_retention_days: Number(e.target.value) })} className="h-9 rounded-xl border border-border bg-surface px-2">{[30, 90, 180, 365, 730].map((n) => <option key={n} value={n}>{n} days</option>)}</select></label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={s.verify_tls} onChange={(e) => void put({ verify_tls: e.target.checked })} className="h-4 w-4 accent-primary" />Check TLS certificates of called hosts</label>
        </div>
      </Panel>
    </div>
  )
}

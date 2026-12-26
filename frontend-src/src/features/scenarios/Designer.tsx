// The scenario designer: details, parameters, the steps (add, reorder, edit their settings, conditions and expected results) and
// the run-level expected results. Saving sends the whole document; the server validates it and says what is wrong.
import { useEffect, useMemo, useState } from 'react'
import { ArrowDown, ArrowUp, CheckSquare, Clock, Copy, FlaskConical, Globe, HeartPulse, ListChecks, Plus, Save, ShieldCheck, SlidersHorizontal, Trash2, User } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Panel } from '@/components/ui/kit'
import { cn } from '@/lib/utils'
import type { Assertion, Meta, Param, ScnDoc, Step } from './api'

export const TYPE_ICON: Record<string, LucideIcon> = { manual: User, approval: ShieldCheck, http: Globe, health: HeartPulse, wait: Clock, check: ListChecks }

const fieldCls = 'mt-1 w-full rounded-lg border border-border bg-surface px-2.5 py-1.5 text-sm'

/** A value typed in a box: JSON when it parses (numbers, true, lists, objects), else the text itself. */
function parseLoose(s: string): unknown {
  const t = s.trim()
  if (t === '') return ''
  try { return JSON.parse(t) } catch { return s }
}
const showLoose = (v: unknown) => (v === undefined ? '' : typeof v === 'string' ? v : JSON.stringify(v))

function JsonBox({ value, onChange, label, rows = 3, disabled }: { value: unknown; onChange: (v: unknown) => void; label: string; rows?: number; disabled?: boolean }) {
  const [txt, setTxt] = useState(value == null ? '' : JSON.stringify(value, null, 2))
  const [bad, setBad] = useState(false)
  useEffect(() => { setTxt(value == null ? '' : JSON.stringify(value, null, 2)) }, [value])
  return (
    <label className="block text-xs font-bold text-gray-600">{label}
      <textarea rows={rows} value={txt} disabled={disabled} spellCheck={false} aria-invalid={bad}
        onChange={(e) => { setTxt(e.target.value); if (!e.target.value.trim()) { setBad(false); onChange(undefined); return } try { onChange(JSON.parse(e.target.value)); setBad(false) } catch { setBad(true) } }}
        className={cn(fieldCls, 'font-mono text-xs', bad && 'border-red-400')} />
      {bad && <span className="text-[11px] font-normal text-red-600">Not valid JSON yet</span>}
    </label>
  )
}

function AssertionRows({ list, onChange, meta, disabled, help }: { list: Assertion[]; onChange: (l: Assertion[]) => void; meta: Meta; disabled?: boolean; help: string }) {
  const set = (i: number, p: Partial<Assertion>) => onChange(list.map((a, j) => (j === i ? { ...a, ...p } : a)))
  return (
    <div className="space-y-2">
      <p className="text-[11px] text-gray-500">{help}</p>
      {list.map((a, i) => {
        const kind = meta.operators.find((o) => o.op === a.op)?.expected
        return (
          <div key={i} className="grid grid-cols-12 items-end gap-2 rounded-xl border border-border bg-muted/30 p-2">
            <label className="col-span-12 text-[11px] font-bold text-gray-600 sm:col-span-4">Value at
              <Input value={a.target} disabled={disabled} onChange={(e) => set(i, { target: e.target.value })} placeholder="status, body.total, steps.s1.status" className="mt-1 h-8 font-mono text-xs" /></label>
            <label className="col-span-6 text-[11px] font-bold text-gray-600 sm:col-span-3">Must
              <select value={a.op} disabled={disabled} onChange={(e) => set(i, { op: e.target.value })} className={cn(fieldCls, 'h-8 py-0 text-xs')} aria-label="Operator">
                {meta.operators.map((o) => <option key={o.op} value={o.op}>{o.label}</option>)}
              </select></label>
            <label className="col-span-6 text-[11px] font-bold text-gray-600 sm:col-span-2">{kind === 'range' ? '[low, high]' : 'Expected'}
              <Input value={showLoose(a.expected)} disabled={disabled || kind === 'none'} onChange={(e) => set(i, { expected: parseLoose(e.target.value) })} className="mt-1 h-8 font-mono text-xs" /></label>
            <label className="col-span-4 text-[11px] font-bold text-gray-600 sm:col-span-1">±
              <Input value={a.tolerance ?? ''} disabled={disabled || !['eq', 'gt', 'ge', 'lt', 'le', 'between', 'in'].includes(a.op)} inputMode="decimal"
                onChange={(e) => set(i, { tolerance: e.target.value === '' ? undefined : Number(e.target.value) })} className="mt-1 h-8 text-xs" aria-label="Tolerance" /></label>
            <label className="col-span-5 flex items-center gap-1.5 pb-2 text-[11px] font-bold text-gray-600 sm:col-span-1">
              <input type="checkbox" checked={a.required !== false} disabled={disabled} onChange={(e) => set(i, { required: e.target.checked })} className="h-4 w-4 accent-primary" />required</label>
            <div className="col-span-3 flex justify-end pb-1 sm:col-span-1">
              <Button size="sm" variant="ghost" disabled={disabled} onClick={() => onChange(list.filter((_, j) => j !== i))} aria-label="Remove this check"><Trash2 className="h-4 w-4 text-red-600" /></Button>
            </div>
          </div>
        )
      })}
      <Button size="sm" variant="outline" disabled={disabled} onClick={() => onChange([...list, { target: '', op: 'eq', expected: '', required: true }])}><Plus className="h-3.5 w-3.5" />Add a check</Button>
    </div>
  )
}

function StepEditor({ step, idx, count, meta, disabled, earlier, onChange, onMove, onRemove, onCopy }: {
  step: Step; idx: number; count: number; meta: Meta; disabled: boolean; earlier: Step[]
  onChange: (s: Step) => void; onMove: (d: -1 | 1) => void; onRemove: () => void; onCopy: () => void
}) {
  const [open, setOpen] = useState(idx === count - 1 && !step.config?.url && !step.config?.instructions)
  const t = meta.step_types.find((x) => x.type === step.type)
  const Icon = TYPE_ICON[step.type] ?? FlaskConical
  const setCfg = (k: string, v: unknown) => onChange({ ...step, config: { ...step.config, [k]: v } })
  return (
    <li className="rounded-2xl border border-border bg-surface shadow-sm">
      <div className="flex items-center gap-2 p-2.5">
        <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-primary/10 text-xs font-black text-primary">{idx + 1}</span>
        <Icon className="h-4 w-4 shrink-0 text-gray-500" aria-hidden />
        <button type="button" onClick={() => setOpen((o) => !o)} className="min-w-0 flex-1 text-start" aria-expanded={open}>
          <span className="block truncate text-sm font-bold text-gray-900">{step.name || t?.label}</span>
          <span className="block truncate text-[11px] text-gray-500">{t?.label} · {step.assertions.length} check(s){step.when ? ' · runs only if its condition holds' : ''}</span>
        </button>
        <Button size="sm" variant="ghost" disabled={disabled || idx === 0} onClick={() => onMove(-1)} aria-label="Move up"><ArrowUp className="h-4 w-4" /></Button>
        <Button size="sm" variant="ghost" disabled={disabled || idx === count - 1} onClick={() => onMove(1)} aria-label="Move down"><ArrowDown className="h-4 w-4" /></Button>
        <Button size="sm" variant="ghost" disabled={disabled} onClick={onCopy} aria-label="Duplicate step"><Copy className="h-4 w-4" /></Button>
        <Button size="sm" variant="ghost" disabled={disabled} onClick={onRemove} aria-label="Remove step"><Trash2 className="h-4 w-4 text-red-600" /></Button>
      </div>
      {open && (
        <div className="space-y-3 border-t border-border p-3">
          <div className="grid gap-2 sm:grid-cols-3">
            <label className="text-xs font-bold text-gray-600 sm:col-span-2">Name<Input value={step.name} disabled={disabled} onChange={(e) => onChange({ ...step, name: e.target.value })} className="mt-1" /></label>
            <label className="text-xs font-bold text-gray-600">Step id<Input value={step.id} disabled={disabled} onChange={(e) => onChange({ ...step, id: e.target.value })} className="mt-1 font-mono" /></label>
          </div>
          {t?.description && <p className="text-[11px] text-gray-500">{t.description}</p>}
          <div className="grid gap-2 sm:grid-cols-2">
            {(t?.fields ?? []).map((f) => (
              f.kind === 'json' ? <div key={f.name} className="sm:col-span-2"><JsonBox label={f.label} value={step.config[f.name]} disabled={disabled} onChange={(v) => setCfg(f.name, v)} /></div>
              : f.kind === 'text' ? <label key={f.name} className="text-xs font-bold text-gray-600 sm:col-span-2">{f.label}<textarea rows={3} value={String(step.config[f.name] ?? '')} disabled={disabled} onChange={(e) => setCfg(f.name, e.target.value)} className={fieldCls} /></label>
              : f.kind === 'choice' ? <label key={f.name} className="text-xs font-bold text-gray-600">{f.label}<select value={String(step.config[f.name] ?? f.options?.[0] ?? '')} disabled={disabled} onChange={(e) => setCfg(f.name, e.target.value)} className={fieldCls}>{f.options?.map((o) => <option key={o}>{o}</option>)}</select></label>
              : f.kind === 'list' ? <label key={f.name} className="text-xs font-bold text-gray-600 sm:col-span-2">{f.label} <span className="font-normal text-gray-400">(one per line)</span><textarea rows={2} value={((step.config[f.name] as string[]) ?? []).join('\n')} disabled={disabled} onChange={(e) => setCfg(f.name, e.target.value.split('\n').map((x) => x.trim()).filter(Boolean))} className={fieldCls} /></label>
              : <label key={f.name} className={cn('text-xs font-bold text-gray-600', f.kind === 'line' && 'sm:col-span-2')}>{f.label}<Input value={String(step.config[f.name] ?? '')} disabled={disabled} inputMode={f.kind === 'number' ? 'decimal' : undefined}
                  onChange={(e) => setCfg(f.name, f.kind === 'number' ? (e.target.value === '' ? '' : Number(e.target.value)) : e.target.value)} className={cn('mt-1', f.kind === 'line' && 'font-mono text-xs')} placeholder={f.name === 'url' ? '${base_url}/health' : undefined} /></label>
            ))}
          </div>
          <div className="grid gap-2 sm:grid-cols-3">
            <label className="text-xs font-bold text-gray-600">Time limit (s)<Input value={step.timeout_s ?? ''} disabled={disabled} inputMode="numeric" onChange={(e) => onChange({ ...step, timeout_s: e.target.value === '' ? undefined : Number(e.target.value) })} className="mt-1" placeholder={String(t?.default_timeout ?? 60)} /></label>
            <label className="text-xs font-bold text-gray-600">Attempts<Input value={step.retry?.max_attempts ?? ''} disabled={disabled} inputMode="numeric" placeholder="scenario's"
              onChange={(e) => onChange({ ...step, retry: e.target.value === '' ? null : { max_attempts: Number(e.target.value), delay_s: step.retry?.delay_s ?? 5 } })} className="mt-1" /></label>
            <label className="text-xs font-bold text-gray-600">Wait between attempts (s)<Input value={step.retry?.delay_s ?? ''} disabled={disabled || !step.retry} inputMode="numeric"
              onChange={(e) => step.retry && onChange({ ...step, retry: { ...step.retry, delay_s: Number(e.target.value || 0) } })} className="mt-1" /></label>
          </div>
          <details className="rounded-xl border border-dashed border-border p-2" open={!!step.when}>
            <summary className="cursor-pointer text-xs font-bold text-gray-700">Run this step only if… (optional)</summary>
            <div className="mt-2 flex flex-wrap items-end gap-2 text-xs">
              <label className="font-bold text-gray-600">Earlier step<select value={step.when?.step ?? ''} disabled={disabled}
                onChange={(e) => onChange({ ...step, when: e.target.value ? { step: e.target.value, target: `steps.${e.target.value}.outcome`, op: 'eq', expected: 'passed', required: true } : null })} className={fieldCls}>
                <option value="">always run</option>{earlier.map((s) => <option key={s.id} value={s.id}>{s.name || s.id}</option>)}</select></label>
              {step.when && <>
                <label className="font-bold text-gray-600">Value<Input value={step.when.target} disabled={disabled} onChange={(e) => onChange({ ...step, when: { ...step.when!, target: e.target.value } })} className="mt-1 h-8 font-mono text-xs" /></label>
                <label className="font-bold text-gray-600">equals<Input value={showLoose(step.when.expected)} disabled={disabled} onChange={(e) => onChange({ ...step, when: { ...step.when!, op: 'eq', expected: parseLoose(e.target.value) } })} className="mt-1 h-8 font-mono text-xs" /></label>
              </>}
            </div>
          </details>
          <div>
            <h5 className="mb-1 flex items-center gap-1.5 text-xs font-extrabold text-gray-800"><CheckSquare className="h-3.5 w-3.5" />Expected results of this step</h5>
            <AssertionRows list={step.assertions} meta={meta} disabled={disabled} onChange={(l) => onChange({ ...step, assertions: l })}
              help={step.type === 'manual' ? 'The person\'s answer: decision (passed / failed), observed.<name> for each value they write down.' : step.type === 'check' ? 'params.<name> for a parameter, steps.<step id>.<value> for an earlier step (steps.s1.body.total), steps.<step id>.outcome for its result.' : 'status, body.<field>, body.items[0].price, headers.<name>, duration_ms.'} />
          </div>
          <label className="block text-xs font-bold text-gray-600">Notes<textarea rows={2} value={step.notes ?? ''} disabled={disabled} onChange={(e) => onChange({ ...step, notes: e.target.value })} className={fieldCls} /></label>
        </div>
      )}
    </li>
  )
}

export function Designer({ name, doc, meta, disabled, saving, onSave }: {
  name: string; doc: ScnDoc; meta: Meta; disabled: boolean; saving: boolean; onSave: (name: string, doc: ScnDoc, note: string) => void
}) {
  const [n, setN] = useState(name)
  const [d, setD] = useState<ScnDoc>(doc)
  const [note, setNote] = useState('')
  useEffect(() => { setN(name); setD(doc) }, [name, doc])
  const dirty = useMemo(() => n !== name || JSON.stringify(d) !== JSON.stringify(doc), [n, d, name, doc])
  const set = (p: Partial<ScnDoc>) => setD((x) => ({ ...x, ...p }))
  const setStep = (i: number, s: Step) => set({ steps: d.steps.map((x, j) => (j === i ? s : x)) })
  const addStep = (type: string) => {
    const t = meta.step_types.find((x) => x.type === type)
    let k = d.steps.length + 1
    while (d.steps.some((s) => s.id === `s${k}`)) k++
    set({ steps: [...d.steps, { id: `s${k}`, name: t?.label ?? type, type, config: type === 'http' ? { method: 'GET', url: '' } : type === 'wait' ? { seconds: 5 } : {}, assertions: type === 'http' ? [{ target: 'status', op: 'eq', expected: 200, required: true }] : [] }] })
  }
  const move = (i: number, dir: -1 | 1) => { const s = [...d.steps]; [s[i], s[i + dir]] = [s[i + dir], s[i]]; set({ steps: s }) }
  const setParam = (i: number, p: Partial<Param>) => set({ parameters: d.parameters.map((x, j) => (j === i ? { ...x, ...p } : x)) })
  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(320px,420px)_1fr]">
      <div className="space-y-4">
        <Panel title="Scenario" icon={SlidersHorizontal} tone="from-teal-500 to-cyan-500">
          <div className="space-y-2.5">
            <label className="block text-xs font-bold text-gray-600">Name<Input value={n} disabled={disabled} onChange={(e) => setN(e.target.value)} className="mt-1" /></label>
            <label className="block text-xs font-bold text-gray-600">Description<textarea rows={3} value={d.description} disabled={disabled} onChange={(e) => set({ description: e.target.value })} className={fieldCls} /></label>
            <div className="grid grid-cols-2 gap-2">
              <label className="text-xs font-bold text-gray-600">Category<Input value={d.category} disabled={disabled} onChange={(e) => set({ category: e.target.value })} className="mt-1" /></label>
              <label className="text-xs font-bold text-gray-600">Priority<select value={d.priority} disabled={disabled} onChange={(e) => set({ priority: e.target.value })} className={fieldCls}>{meta.priorities.map((p) => <option key={p}>{p}</option>)}</select></label>
            </div>
            <label className="block text-xs font-bold text-gray-600">Tags <span className="font-normal text-gray-400">(comma separated)</span><Input value={d.tags.join(', ')} disabled={disabled} onChange={(e) => set({ tags: e.target.value.split(',').map((x) => x.trim()).filter(Boolean) })} className="mt-1" /></label>
            <div className="grid grid-cols-3 gap-2">
              <label className="text-xs font-bold text-gray-600">Run time limit (s)<Input value={d.timeout_s} disabled={disabled} inputMode="numeric" onChange={(e) => set({ timeout_s: Number(e.target.value || 0) })} className="mt-1" /></label>
              <label className="text-xs font-bold text-gray-600">Attempts per step<Input value={d.retry.max_attempts} disabled={disabled} inputMode="numeric" onChange={(e) => set({ retry: { ...d.retry, max_attempts: Number(e.target.value || 1) } })} className="mt-1" /></label>
              <label className="text-xs font-bold text-gray-600">Between (s)<Input value={d.retry.delay_s} disabled={disabled} inputMode="numeric" onChange={(e) => set({ retry: { ...d.retry, delay_s: Number(e.target.value || 0) } })} className="mt-1" /></label>
            </div>
            <label className="block text-xs font-bold text-gray-600">Preconditions <span className="font-normal text-gray-400">(one per line: shown before a run)</span>
              <textarea rows={2} value={d.preconditions.join('\n')} disabled={disabled} onChange={(e) => set({ preconditions: e.target.value.split('\n').map((x) => x.trim()).filter(Boolean) })} className={fieldCls} /></label>
          </div>
        </Panel>
        <Panel title="Parameters" icon={SlidersHorizontal} tone="from-sky-500 to-indigo-500" info="Use ${name} in any step setting. A secret parameter has no default: its value is asked when a real run starts, stored encrypted and never shown again.">
          <div className="space-y-2">
            {d.parameters.map((p, i) => (
              <div key={i} className="grid grid-cols-12 items-end gap-2">
                <label className="col-span-4 text-[11px] font-bold text-gray-600">Name<Input value={p.name} disabled={disabled} onChange={(e) => setParam(i, { name: e.target.value })} className="mt-1 h-8 font-mono text-xs" /></label>
                <label className="col-span-5 text-[11px] font-bold text-gray-600">Default<Input value={p.secret ? '' : showLoose(p.default)} disabled={disabled || p.secret} placeholder={p.secret ? 'asked at run time' : ''} onChange={(e) => setParam(i, { default: parseLoose(e.target.value) })} className="mt-1 h-8 font-mono text-xs" /></label>
                <label className="col-span-2 flex items-center gap-1 pb-2 text-[11px] font-bold text-gray-600"><input type="checkbox" checked={!!p.secret} disabled={disabled} onChange={(e) => setParam(i, { secret: e.target.checked, default: e.target.checked ? undefined : p.default })} className="h-4 w-4 accent-primary" />secret</label>
                <Button size="sm" variant="ghost" className="col-span-1 mb-1" disabled={disabled} onClick={() => set({ parameters: d.parameters.filter((_, j) => j !== i) })} aria-label="Remove parameter"><Trash2 className="h-4 w-4 text-red-600" /></Button>
              </div>
            ))}
            <Button size="sm" variant="outline" disabled={disabled} onClick={() => set({ parameters: [...d.parameters, { name: `param${d.parameters.length + 1}`, default: '' }] })}><Plus className="h-3.5 w-3.5" />Add a parameter</Button>
          </div>
        </Panel>
        <Panel title="Expected results of the run" icon={CheckSquare} tone="from-emerald-500 to-teal-500">
          <AssertionRows list={d.expected} meta={meta} disabled={disabled} onChange={(l) => set({ expected: l })} help="Checked after the last step over the totals: passed, failed, skipped, inconclusive, error, timed_out, steps." />
        </Panel>
      </div>
      <div className="space-y-4">
        <Panel title={`Steps (${d.steps.length})`} icon={ListChecks} tone="from-violet-500 to-fuchsia-500"
          actions={<div className="flex flex-wrap gap-1.5">{meta.step_types.map((t) => { const I = TYPE_ICON[t.type] ?? FlaskConical; return <Button key={t.type} size="sm" variant="outline" disabled={disabled} onClick={() => addStep(t.type)} title={t.description}><I className="h-3.5 w-3.5" />{t.label}</Button> })}</div>}>
          {d.steps.length === 0 ? <p className="py-6 text-center text-sm text-gray-500">No step yet: add one with the buttons above. Steps run from top to bottom; a step that fails stops the run.</p> : (
            <ol className="space-y-2">
              {d.steps.map((s, i) => (
                <StepEditor key={i} step={s} idx={i} count={d.steps.length} meta={meta} disabled={disabled} earlier={d.steps.slice(0, i)}
                  onChange={(x) => setStep(i, x)} onMove={(dir) => move(i, dir)} onRemove={() => set({ steps: d.steps.filter((_, j) => j !== i) })}
                  onCopy={() => { let k = d.steps.length + 1; while (d.steps.some((x) => x.id === `s${k}`)) k++; const c = { ...JSON.parse(JSON.stringify(s)), id: `s${k}`, name: `${s.name} (copy)` }; set({ steps: [...d.steps.slice(0, i + 1), c, ...d.steps.slice(i + 1)] }) }} />
              ))}
            </ol>
          )}
        </Panel>
        {!disabled && (
          <div className="sticky bottom-3 z-10 flex flex-wrap items-center gap-2 rounded-2xl border border-border bg-surface/95 p-3 shadow-card backdrop-blur">
            <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="What changed (optional)" className="h-9 min-w-[200px] flex-1" aria-label="Change note" />
            <span className="text-xs text-gray-500">{dirty ? 'Unsaved changes' : 'Saved'}</span>
            <Button disabled={!dirty || saving || !n.trim()} onClick={() => onSave(n, d, note)}><Save className="h-4 w-4" />{saving ? 'Saving…' : 'Save draft'}</Button>
          </div>
        )}
      </div>
    </div>
  )
}

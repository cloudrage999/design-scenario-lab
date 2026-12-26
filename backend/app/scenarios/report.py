"""Run reports from the stored run (never from anything re-computed): HTML for people, JSON for tools, CSV for spreadsheets.

Every report names the scenario version and the SHA-256 of the exact document that ran, so a result can be tied to what was
executed. Secret parameters are already masked in what is stored.
"""
from __future__ import annotations

import csv
import html
import io
import json
from typing import Any, Dict

COLOR = {"passed": "#16a34a", "failed": "#dc2626", "error": "#b91c1c", "timed_out": "#ea580c", "inconclusive": "#ca8a04",
         "skipped": "#64748b", "cancelled": "#475569", "waiting": "#2563eb", "running": "#2563eb", "queued": "#64748b", "pending": "#94a3b8"}


def e(v: Any) -> str:
    return html.escape("" if v is None else (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)))


def to_json(d: Dict[str, Any], ver: Dict[str, Any]) -> str:
    return json.dumps({"scenario": d["scenario"], "version": ver["version"], "sha256": ver["sha256"], "run": d["run"],
                       "steps": d["steps"], "document": ver["doc"]}, ensure_ascii=False, indent=2, default=str)


def to_csv(d: Dict[str, Any]) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["run", "step", "step name", "type", "step status", "attempts", "duration ms", "assertion", "target", "operator",
                "expected", "actual", "assertion status", "required", "reason"])
    for s in d["steps"]:
        rows = s["assertions"] or [None]
        for a in rows:
            w.writerow([d["run"]["id"], s["step_id"], s["name"], s["type"], s["status"], s["attempts"], s["duration_ms"],
                        *(["", "", "", "", "", "", "", ""] if a is None else
                          [a["id"], a["target"], a["op"], json.dumps(a["expected"], default=str), json.dumps(a["actual"], default=str),
                           a["status"], a["required"], a["reason"]])])
    return "\ufeff" + out.getvalue()                       # BOM: spreadsheets read the text as UTF-8


def to_html(d: Dict[str, Any], ver: Dict[str, Any]) -> str:
    run, sc = d["run"], d["scenario"]
    st = run["status"]
    summary = run.get("summary") or {}
    rows = []
    for s in d["steps"]:
        asr = "".join(
            f"<tr class='a'><td></td><td colspan='2'><span class='dot' style='background:{COLOR.get(a['status'], '#64748b')}'></span>"
            f"{e(a.get('label') or a['id'])}: <code>{e(a['target'] or '(output)')}</code> {e(a['op'])} <code>{e(a['expected'])}</code></td>"
            f"<td><code>{e(a['actual'])}</code></td><td><b style='color:{COLOR.get(a['status'], '#64748b')}'>{e(a['status'])}</b>"
            f"{'' if a['required'] else ' <span class=sub>(optional)</span>'}<div class='sub'>{e(a['reason'])}</div></td></tr>"
            for a in s["assertions"])
        extra = ""
        if s.get("error"):
            extra += f"<div class='err'>{e(s['error'])}</div>"
        if s.get("decided_by"):
            extra += f"<div class='sub'>decided by {e(s['decided_by'])}{': ' + e(s['note']) if s.get('note') else ''}</div>"
        dur = "" if s["duration_ms"] is None else "%.0f ms" % s["duration_ms"]
        tries = "" if (s["attempts"] or 0) <= 1 else " · %d attempts" % s["attempts"]
        rows.append(f"<tr><td>{s['idx'] + 1}</td><td><b>{e(s['name'])}</b><div class='sub'>{e(s['type'])} · {e(s['step_id'])}</div>{extra}</td>"
                    f"<td>{dur}{tries}</td><td></td>"
                    f"<td><span class='badge' style='background:{COLOR.get(s['status'], '#64748b')}'>{e(s['status'])}</span></td></tr>{asr}")
    exp = "".join(f"<li><b style='color:{COLOR.get(a['status'], '#64748b')}'>{e(a['status'])}</b> {e(a['target'])} {e(a['op'])} "
                  f"<code>{e(a['expected'])}</code>, actual <code>{e(a['actual'])}</code></li>" for a in run.get("expected") or [])
    params = "".join(f"<tr><td><code>{e(k)}</code></td><td><code>{e(v)}</code></td></tr>" for k, v in (run.get("params") or {}).items())
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{e(sc['name'])}: run {e(run['id'])}</title>
<style>body{{font:13px/1.5 system-ui,Segoe UI,Roboto,sans-serif;color:#0f172a;margin:0;background:#f8fafc}}.wrap{{max-width:1100px;margin:24px auto;padding:0 16px}}
.hero{{background:linear-gradient(135deg,#0f766e,#0891b2);color:#fff;border-radius:16px;padding:18px 22px}}.hero h1{{margin:0 0 4px;font-size:20px}}
.card{{background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:12px 16px;margin-top:14px}}table{{width:100%;border-collapse:collapse}}
th,td{{padding:6px 8px;border-bottom:1px solid #eef2f7;text-align:left;vertical-align:top}}th{{font-size:11px;text-transform:uppercase;color:#64748b}}
tr.a td{{background:#fafcff;font-size:12px}}.badge{{color:#fff;border-radius:999px;padding:2px 9px;font-weight:700;font-size:11px}}
.dot{{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}}.sub{{color:#64748b;font-size:11.5px}}.err{{color:#b91c1c;font-size:12px}}
code{{font:12px ui-monospace,Consolas,monospace;background:#f1f5f9;padding:1px 4px;border-radius:4px;word-break:break-all}}
.kpi{{display:inline-block;margin-right:18px}}.kpi b{{font-size:18px}}@media print{{body{{background:#fff}}.card{{break-inside:avoid}}}}</style></head><body><div class="wrap">
<div class="hero"><h1>{e(sc['name'])}</h1><div>Run <b>{e(run['id'])}</b> · {e(run['mode'].replace('_', ' '))} · version {ver['version']} ·
started by {e(run.get('started_by_name'))} · {e(run.get('started_at'))} → {e(run.get('finished_at'))}</div>
<div style="margin-top:8px"><span class="badge" style="background:{COLOR.get(st, '#64748b')};font-size:13px">{e(st)}</span>
{f" <span>{e(run['error'])}</span>" if run.get('error') else ''}</div></div>
<div class="card">{''.join(f"<span class='kpi'><b>{summary.get(k, 0)}</b> {k.replace('_', ' ')}</span>" for k in ('passed', 'failed', 'skipped', 'inconclusive', 'error', 'timed_out'))}
<div class="sub">Document SHA-256 {e(ver['sha256'])}</div></div>
{f"<div class='card'><b>Expected results of the scenario</b><ul>{exp}</ul></div>" if exp else ''}
{f"<div class='card'><b>Parameters</b><table>{params}</table></div>" if params else ''}
<div class="card"><table><thead><tr><th>#</th><th>Step</th><th>Expected</th><th>Actual</th><th>Status</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<p class="sub">Scenario Lab · generated from the stored run, not recomputed.</p></div></body></html>"""

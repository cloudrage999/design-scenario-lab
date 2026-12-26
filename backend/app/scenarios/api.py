"""Scenario Lab HTTP API (/api/scenarios). Who may do what:

    view scenarios, runs, reports      every signed-in person
    create a scenario                  every signed-in person (they become its owner)
    edit, submit, mark ready, archive  the owner or an administrator
    review (approve, request changes)  an administrator who did not write the version (four eyes)
    run, cancel                        the owner or an administrator (a real run needs an approved scenario made ready)
    decide a manual step               the person who started the run, the owner or an administrator; an approval step:
                                       an administrator
    settings (allowed hosts, limits)   administrators

Every change is written to the audit log.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from auth import get_current_user
from deps import require_admin

from . import assertions as AS
from . import model as M
from . import report as R
from . import steps as ST
from .executor import Executor, new_run_id

router = APIRouter(prefix="/api/scenarios", tags=["scenarios"])
executor: Optional[Executor] = None
_audit = None


def E() -> Executor:
    if executor is None:
        raise HTTPException(503, "Scenario Lab is starting: try again in a moment")
    return executor


def err(status: int, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail=message)


def audit(user, event: str, detail: str, severity: str = "info", **kw) -> None:
    if _audit is not None:
        _audit.write_audit_background(user["user_id"], user.get("username"), event, detail[:900], None, severity, category="scenario", **kw)


def sha(doc: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def is_editor(user, sc) -> bool:
    return user.get("role") == "admin" or sc.get("owner_id") == user.get("user_id")


async def _sc(sid: int) -> Dict[str, Any]:
    sc = await E().one("SELECT * FROM scn_scenarios WHERE id = :s", s=sid)
    if not sc:
        raise err(404, "Scenario not found")
    return sc


async def _ver(sid: int, v: int) -> Dict[str, Any]:
    row = await E().one("SELECT * FROM scn_versions WHERE scenario_id = :s AND version = :v", s=sid, v=v)
    if not row:
        raise err(404, f"Version {v} not found")
    return row


async def _event(sid, action, frm, to, version, user, comment="") -> None:
    await E().q("INSERT INTO scn_events (scenario_id, action, from_status, to_status, version, user_id, username, comment) "
                "VALUES (:s, :a, :f, :t, :v, :u, :n, :c)", s=sid, a=action, f=frm, t=to, v=version, u=user.get("user_id"),
                n=user.get("username"), c=(comment or "")[:2000])


def _validate(doc: Dict[str, Any]) -> Dict[str, Any]:
    try:
        return M.validate(doc, ST.TYPES)
    except M.ModelError as e:
        raise err(422, e.message)


def _actions(user, sc, author) -> List[str]:
    return [a for a in M.TRANSITIONS if M.TRANSITIONS[a][2] != "system" and M.can(a, sc["status"], user, sc, author) is None]


# ---- metadata -----------------------------------------------------------------------------------------------------------------
@router.get("/meta")
async def meta(user=Depends(get_current_user)):
    return {"step_types": ST.catalog(), "operators": [{"op": k, "label": v[0], "expected": v[1]} for k, v in AS.OPS.items()],
            "statuses": list(M.STATUSES), "priorities": list(M.PRIORITIES), "assertion_statuses": list(AS.STATUSES),
            "transitions": {k: {"from": list(v[0]), "to": v[1], "who": v[2]} for k, v in M.TRANSITIONS.items()}}


# ---- scenarios ----------------------------------------------------------------------------------------------------------------
class ScenarioIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=160)
    doc: Dict[str, Any] = Field(default_factory=dict)
    note: str = Field("", max_length=500)


class ScenarioPut(ScenarioIn):
    lock_version: int


@router.get("")
async def list_scenarios(status: Optional[str] = Query(None, max_length=20), q: str = Query("", max_length=80),
                         user=Depends(get_current_user)):
    lq = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = await E().q(
        "SELECT s.*, r.id AS last_run_id, r.status AS last_run_status, r.mode AS last_run_mode, r.finished_at AS last_run_at "
        "FROM scn_scenarios s LEFT JOIN LATERAL (SELECT id, status, mode, finished_at FROM scn_runs WHERE scenario_id = s.id "
        "ORDER BY created_at DESC LIMIT 1) r ON TRUE WHERE (CAST(:st AS TEXT) IS NULL OR s.status = :st) "
        "AND (:q = '' OR s.name ILIKE :lq ESCAPE '\\' OR s.category ILIKE :lq ESCAPE '\\') ORDER BY s.updated_at DESC LIMIT 500",
        st=status, q=q, lq=lq)
    return {"scenarios": rows}


@router.post("", status_code=201)
async def create(body: ScenarioIn, user=Depends(get_current_user)):
    doc = _validate(body.doc)
    sc = await E().one("INSERT INTO scn_scenarios (name, owner_id, owner_name, category, tags, priority) VALUES (:n, :o, :on, :c, CAST(:t AS JSONB), :p) RETURNING *",
                       n=body.name, o=user["user_id"], on=user.get("username"), c=doc["category"], t=json.dumps(doc["tags"]), p=doc["priority"])
    await E().q("INSERT INTO scn_versions (scenario_id, version, doc, sha256, author_id, author_name, note) VALUES (:s, 1, CAST(:d AS JSONB), :h, :u, :n, :note)",
                s=sc["id"], d=json.dumps(doc), h=sha(doc), u=user["user_id"], n=user.get("username"), note=body.note)
    await _event(sc["id"], "create", None, M.DRAFT, 1, user)
    audit(user, "scenario_created", f"scenario #{sc['id']} {body.name!r}", target=f"scenario {sc['id']}", outcome="success")
    return await get(sc["id"], user)


@router.get("/{sid}")
async def get(sid: int, user=Depends(get_current_user)):
    sc = await _sc(sid)
    cur = await _ver(sid, sc["current_version"])
    events = await E().q("SELECT * FROM scn_events WHERE scenario_id = :s ORDER BY id DESC LIMIT 100", s=sid)
    return {"scenario": sc, "version": cur, "can_edit": is_editor(user, sc) and sc["status"] not in (M.IN_REVIEW, M.RUNNING, M.ARCHIVED),
            "actions": _actions(user, sc, cur["author_id"]), "can_run": is_editor(user, sc) and sc["status"] in M.RUNNABLE and sc["approved_version"] is not None,
            "can_dry_run": is_editor(user, sc) and sc["status"] != M.ARCHIVED, "events": events}


@router.put("/{sid}")
async def update(sid: int, body: ScenarioPut, user=Depends(get_current_user)):
    """Edit. In draft the draft version changes in place. Past draft (approved, ready, passed, failed, cancelled) a NEW draft
    version is started and the scenario goes back to draft: what was approved is never changed."""
    sc = await _sc(sid)
    if not is_editor(user, sc):
        raise err(403, "Only the owner or an administrator may edit this scenario")
    if sc["status"] in (M.IN_REVIEW, M.RUNNING, M.ARCHIVED):
        raise err(409, f"Not editable while the scenario is {sc['status'].replace('_', ' ')}")
    if body.lock_version != sc["lock_version"]:
        raise err(409, "Someone else changed this scenario meanwhile: reload it")
    doc = _validate(body.doc)
    cur = await _ver(sid, sc["current_version"])
    if sc["status"] == M.DRAFT and not cur["frozen"]:
        v = sc["current_version"]
        await E().q("UPDATE scn_versions SET doc = CAST(:d AS JSONB), sha256 = :h, note = :note, updated_at = now(), author_id = :u, author_name = :n "
                    "WHERE scenario_id = :s AND version = :v", d=json.dumps(doc), h=sha(doc), note=body.note, u=user["user_id"],
                    n=user.get("username"), s=sid, v=v)
    else:
        v = sc["current_version"] + 1
        await E().q("INSERT INTO scn_versions (scenario_id, version, doc, sha256, author_id, author_name, note) VALUES (:s, :v, CAST(:d AS JSONB), :h, :u, :n, :note)",
                    s=sid, v=v, d=json.dumps(doc), h=sha(doc), u=user["user_id"], n=user.get("username"), note=body.note)
        await _event(sid, "new_version", sc["status"], M.DRAFT, v, user, body.note)
    await E().q("UPDATE scn_scenarios SET name = :n, category = :c, tags = CAST(:t AS JSONB), priority = :p, current_version = :v, status = :st, "
                "lock_version = lock_version + 1, updated_at = now() WHERE id = :s",
                n=body.name, c=doc["category"], t=json.dumps(doc["tags"]), p=doc["priority"], v=v, st=M.DRAFT, s=sid)
    audit(user, "scenario_edited", f"scenario #{sid} v{v}", target=f"scenario {sid}", outcome="success")
    return await get(sid, user)


@router.post("/{sid}/duplicate", status_code=201)
async def duplicate(sid: int, user=Depends(get_current_user)):
    sc = await _sc(sid)
    cur = await _ver(sid, sc["current_version"])
    return await create(ScenarioIn(name=f"{sc['name']} (copy)"[:160], doc=cur["doc"], note=f"copy of #{sid} v{cur['version']}"), user)


class ActionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comment: str = Field("", max_length=2000)


@router.post("/{sid}/actions/{action}")
async def act(sid: int, action: str, body: ActionIn, user=Depends(get_current_user)):
    sc = await _sc(sid)
    cur = await _ver(sid, sc["current_version"])
    why = M.can(action, sc["status"], user, sc, cur["author_id"])
    if why:
        raise err(409 if "not possible" in why or "unknown" in why else 403, why[0].upper() + why[1:])
    if action == "request_changes" and not body.comment.strip():
        raise err(422, "Say what should change")
    to = M.TRANSITIONS[action][1]
    extra = ""
    if action == "submit":
        await E().q("UPDATE scn_versions SET frozen = TRUE WHERE scenario_id = :s AND version = :v", s=sid, v=cur["version"])
    if action == "approve":
        extra = ", approved_version = :v"
    rows = await E().q(f"UPDATE scn_scenarios SET status = :to, updated_at = now(), lock_version = lock_version + 1{extra} "
                       "WHERE id = :s AND status = :frm RETURNING id", to=to, s=sid, frm=sc["status"], v=cur["version"])
    if not rows:
        raise err(409, "The scenario changed meanwhile: reload it")
    await _event(sid, action, sc["status"], to, cur["version"], user, body.comment)
    audit(user, f"scenario_{action}", f"scenario #{sid} v{cur['version']}: {sc['status']} -> {to}" + (f" ({body.comment[:200]})" if body.comment else ""),
          "warning" if action == "approve" else "info", target=f"scenario {sid}", outcome="success")
    return await get(sid, user)


@router.get("/{sid}/versions")
async def versions(sid: int, user=Depends(get_current_user)):
    await _sc(sid)
    return {"versions": await E().q("SELECT version, sha256, author_name, note, frozen, created_at, updated_at FROM scn_versions "
                                    "WHERE scenario_id = :s ORDER BY version DESC", s=sid)}


@router.get("/{sid}/versions/compare")
async def compare_versions(sid: int, a: int, b: int, user=Depends(get_current_user)):
    va, vb = await _ver(sid, a), await _ver(sid, b)
    return {"a": a, "b": b, "changes": M.diff(va["doc"], vb["doc"])}


@router.get("/{sid}/versions/{v}")
async def version(sid: int, v: int, user=Depends(get_current_user)):
    return await _ver(sid, v)


# ---- runs ---------------------------------------------------------------------------------------------------------------------
class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["execute", "dry_run"] = "execute"
    params: Dict[str, Any] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(None, max_length=80)


@router.post("/{sid}/runs", status_code=201)
async def start_run(sid: int, body: RunIn, user=Depends(get_current_user)):
    sc = await _sc(sid)
    if not is_editor(user, sc):
        raise err(403, "Only the owner or an administrator may run this scenario")
    if body.mode == "execute":
        if sc["status"] not in M.RUNNABLE or sc["approved_version"] is None:
            raise err(409, "A real run needs an approved scenario that was made ready (a dry run is possible at any time)")
        v = sc["approved_version"]
    else:
        if sc["status"] == M.ARCHIVED:
            raise err(409, "The scenario is archived")
        v = sc["current_version"]
    if body.idempotency_key:
        same = await E().one("SELECT id FROM scn_runs WHERE scenario_id = :s AND idempotency_key = :k", s=sid, k=body.idempotency_key)
        if same:
            return await run_detail(same["id"], user)
    ver = await _ver(sid, v)
    known = {p["name"] for p in ver["doc"].get("parameters", [])}
    unknown = set(body.params) - known
    if unknown:
        raise err(422, f"Unknown parameter(s): {', '.join(sorted(unknown))}")
    if body.mode == "execute":
        busy = await E().one("SELECT id FROM scn_runs WHERE scenario_id = :s AND mode = 'execute' AND status IN ('queued', 'running', 'waiting')", s=sid)
        if busy:
            raise err(409, f"Run {busy['id']} of this scenario is still open: wait for it or cancel it")
    missing = [p["name"] for p in ver["doc"].get("parameters", []) if p.get("secret") and body.mode == "execute"
               and body.params.get(p["name"]) in (None, "")]
    if missing:
        raise err(422, f"Give the value of the secret parameter(s) {', '.join(missing)} for this run")
    params = seal(body.params, ver["doc"])
    rid = new_run_id()
    await E().q("INSERT INTO scn_runs (id, scenario_id, version, sha256, mode, params, started_by, started_by_name, idempotency_key) "
                "VALUES (:r, :s, :v, :h, :m, CAST(:p AS JSONB), :u, :n, :k)", r=rid, s=sid, v=v, h=ver["sha256"], m=body.mode,
                p=json.dumps(params, default=str), u=user["user_id"], n=user.get("username"), k=body.idempotency_key)
    audit(user, "scenario_run_started", f"scenario #{sid} v{v} {body.mode} run {rid}", target=f"scenario {sid}", outcome="success", session_id=rid)
    return await run_detail(rid, user)


@router.get("/{sid}/runs")
async def runs_of(sid: int, limit: int = Query(50, ge=1, le=500), user=Depends(get_current_user)):
    await _sc(sid)
    return {"runs": await E().q("SELECT id, version, mode, status, started_by_name, created_at, started_at, finished_at, summary, error "
                                "FROM scn_runs WHERE scenario_id = :s ORDER BY created_at DESC LIMIT :l", s=sid, l=limit)}


async def _run(rid: str) -> Dict[str, Any]:
    run = await E().one("SELECT * FROM scn_runs WHERE id = :r", r=rid)
    if not run:
        raise err(404, "Run not found")
    return run


def seal(params: Dict[str, Any], doc: Dict[str, Any]) -> Dict[str, Any]:
    """Secret parameter values are stored encrypted with the platform key; only the executor decrypts them."""
    from config import settings
    secret = {p["name"] for p in doc.get("parameters", []) if p.get("secret")}
    return {k: ({"$enc": settings.encrypt_password(str(v))} if k in secret and v not in (None, "") else v) for k, v in params.items()}


def _mask_params(run, doc) -> Dict[str, Any]:
    secret = {p["name"] for p in doc.get("parameters", []) if p.get("secret")}
    return {k: ("••••" if k in secret else v) for k, v in (run["params"] or {}).items()}


@router.get("/runs/compare")
async def compare_runs(a: str, b: str, user=Depends(get_current_user)):
    ra, rb = await run_detail(a, user), await run_detail(b, user)
    sa = {s["step_id"]: s for s in ra["steps"]}
    rows = []
    for s in rb["steps"]:
        o = sa.pop(s["step_id"], None)
        rows.append({"step_id": s["step_id"], "name": s["name"], "a": o and o["status"], "b": s["status"],
                     "changed": (o or {}).get("status") != s["status"],
                     "assertions": [{"id": x["id"], "a": next((y["actual"] for y in (o or {}).get("assertions", []) if y["id"] == x["id"]), None),
                                     "b": x["actual"], "a_status": next((y["status"] for y in (o or {}).get("assertions", []) if y["id"] == x["id"]), None),
                                     "b_status": x["status"]} for x in s.get("assertions", [])]})
    rows += [{"step_id": k, "name": v["name"], "a": v["status"], "b": None, "changed": True, "assertions": []} for k, v in sa.items()]
    return {"a": {k: ra["run"][k] for k in ("id", "status", "version", "mode")}, "b": {k: rb["run"][k] for k in ("id", "status", "version", "mode")},
            "same_version": ra["run"]["sha256"] == rb["run"]["sha256"], "steps": rows}


@router.get("/runs/{rid}")
async def run_detail(rid: str, user=Depends(get_current_user)):
    run = await _run(rid)
    ver = await _ver(run["scenario_id"], run["version"])
    rows = {r["idx"]: r for r in await E().q("SELECT * FROM scn_run_steps WHERE run_id = :r ORDER BY idx", r=rid)}
    steps = []
    for i, s in enumerate(ver["doc"]["steps"]):
        r = rows.get(i) or {"status": "pending", "attempts": 0, "output": None, "assertions": []}
        steps.append({"idx": i, "step_id": s["id"], "name": s["name"], "type": s["type"], "config": s["config"], "status": r["status"],
                      "attempts": r.get("attempts", 0), "started_at": r.get("started_at"), "finished_at": r.get("finished_at"),
                      "duration_ms": r.get("duration_ms"), "output": r.get("output"), "assertions": r.get("assertions") or [],
                      "error": r.get("error"), "decided_by": r.get("decided_by"), "note": r.get("note"),
                      "needs_person": ST.TYPES[s["type"]].needs_person if s["type"] in ST.TYPES else False})
    sc = await _sc(run["scenario_id"])
    return {"run": {**run, "params": _mask_params(run, ver["doc"])}, "scenario": {"id": sc["id"], "name": sc["name"]}, "steps": steps,
            "can_cancel": run["status"] in ("queued", "running", "waiting") and is_editor(user, sc),
            "can_decide": run["status"] == "waiting" and (is_editor(user, sc) or run["started_by"] == user["user_id"])}


@router.post("/runs/{rid}/cancel")
async def cancel_run(rid: str, user=Depends(get_current_user)):
    run = await _run(rid)
    if not is_editor(user, await _sc(run["scenario_id"])):
        raise err(403, "Only the owner or an administrator may cancel this run")
    try:
        st = await E().cancel(rid)
    except M.ModelError as e:
        raise err(409, e.message)
    audit(user, "scenario_run_cancelled", f"run {rid}", "warning", target=f"scenario {run['scenario_id']}", outcome="success", session_id=rid)
    return {"status": st}


class DecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    passed: bool
    note: str = Field("", max_length=2000)
    observed: Dict[str, Any] = Field(default_factory=dict)


@router.post("/runs/{rid}/steps/{idx}/decide")
async def decide(rid: str, idx: int, body: DecideIn, user=Depends(get_current_user)):
    run = await _run(rid)
    sc = await _sc(run["scenario_id"])
    if not (is_editor(user, sc) or run["started_by"] == user["user_id"]):
        raise err(403, "Only the person who started the run, the owner or an administrator may decide")
    try:
        res = await E().decide(rid, idx, user, body.passed, body.note, body.observed)
    except M.ModelError as e:
        raise err(409 if "not waiting" in e.message else 403, e.message)
    audit(user, "scenario_step_decided", f"run {rid} step {idx + 1}: {'passed' if body.passed else 'failed'}" + (f" ({body.note[:200]})" if body.note else ""),
          target=f"scenario {run['scenario_id']}", outcome=res["status"], session_id=rid)
    return res


@router.get("/runs/{rid}/report")
async def report(rid: str, fmt: Literal["html", "json", "csv"] = "html", user=Depends(get_current_user)):
    d = await run_detail(rid, user)
    ver = await _ver(d["run"]["scenario_id"], d["run"]["version"])
    audit(user, "scenario_report_exported", f"run {rid} as {fmt}", target=f"scenario {d['run']['scenario_id']}", session_id=rid)
    name = f"scenario-{d['run']['scenario_id']}-run-{rid}"
    if fmt == "json":
        body = R.to_json(d, ver)
        return Response(body, media_type="application/json", headers={"Content-Disposition": f'attachment; filename="{name}.json"'})
    if fmt == "csv":
        return Response(R.to_csv(d), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
    return HTMLResponse(R.to_html(d, ver))


# ---- settings -----------------------------------------------------------------------------------------------------------------
class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allowed_hosts: Optional[List[str]] = Field(None, max_length=200)
    max_concurrent_runs: Optional[int] = Field(None, ge=1, le=50)
    verify_tls: Optional[bool] = None
    run_retention_days: Optional[int] = Field(None, ge=1, le=3650)


@router.get("/settings/current")
async def get_settings(user=Depends(get_current_user)):
    return await E().settings()


@router.put("/settings/current")
async def put_settings(body: SettingsIn, user=Depends(require_admin)):
    vals = {k: v for k, v in body.model_dump().items() if v is not None}
    if "allowed_hosts" in vals:
        clean = []
        for h in vals["allowed_hosts"]:
            h = str(h).strip().lower()
            if not h:
                continue
            if any(c in h for c in "/ @?#") or h in ("*", "*."):
                raise err(422, f"{h!r}: a host name, host:port or *.domain (no paths, no plain *)")
            clean.append(h[:255])
        vals["allowed_hosts"] = sorted(set(clean))
    for k, v in vals.items():
        await E().q("INSERT INTO scn_settings (key, value) VALUES (:k, CAST(:v AS JSONB)) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                    k=k, v=json.dumps(v))
    audit(user, "scenario_settings", ", ".join(f"{k}={v}" for k, v in vals.items()), "warning")
    return await E().settings()

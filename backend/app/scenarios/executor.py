"""The execution engine. Runs live in PostgreSQL, so they survive a restart and any backend slot can carry them.

    queued ──claim──▶ running ──▶ passed | failed | error | cancelled | timed_out
                         │  ▲
          a person must  ▼  │ the person decided
                       waiting

* Claim: a backend takes the oldest queued run with FOR UPDATE SKIP LOCKED, so a run is executed by exactly one process.
  At most `max_concurrent_runs` (setting) run at once across all slots.
* Heartbeat: the holder writes `heartbeat` every few seconds. A running run whose heartbeat is older than STALE_S (its
  process died) is put back in the queue and resumed from the first step that has not finished; finished steps are never
  repeated. The step that was in progress when the process died runs again (at least once for that one step).
* Steps run one after the other. Each has a timeout (asyncio.wait_for) and a retry policy (tried again after `delay_s` when it
  failed, errored or timed out). A step that needs a person (manual, approval) parks the run in `waiting` and frees the worker;
  the person's decision puts it back in the queue.
* Cancel: `cancel_requested` is checked between steps and every heartbeat; a running step is cancelled.
* The whole run has a deadline (the scenario's timeout_s). Past it, the run ends as timed_out.
* After the last step, the scenario's expected results (run-level assertions) are checked over the totals.
* A run passes only when every step passed or was skipped on purpose (a false condition, a dry run) and every required
  expected result passed. Inconclusive is never counted as passed.
* Dry run: every step is validated and walked through, nothing is called and no person is asked; the scenario's status is
  not changed.

Nothing here runs code written by a user: step types are fixed (steps.py).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import socket
import time
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from . import assertions as AS
from . import model as M
from . import steps as ST

log = logging.getLogger(__name__)
HEARTBEAT_S = 3.0
STALE_S = 30.0
POLL_S = 1.0
FINAL = ("passed", "failed", "error", "cancelled", "timed_out")
STEP_BAD = (AS.FAILED, AS.ERROR, AS.TIMED_OUT, AS.INCONCLUSIVE)
DEFAULT_SETTINGS = {"max_concurrent_runs": 4, "allowed_hosts": [], "verify_tls": True, "run_retention_days": 180}


def worker_name() -> str:
    return f"{os.getenv('HOSTNAME') or socket.gethostname()}:{os.getpid()}"


def unseal(params: Dict[str, Any]) -> Dict[str, Any]:
    """The values of secret parameters, decrypted for this run only (they are stored encrypted, see api.seal)."""
    from config import settings
    return {k: (settings.decrypt_password(v["$enc"]) if isinstance(v, dict) and "$enc" in v else v) for k, v in params.items()}


def new_run_id() -> str:
    return secrets.token_hex(8)


class Executor:
    def __init__(self, engine, audit=None, name: Optional[str] = None):
        self.engine, self.audit, self.name = engine, audit, name or worker_name()
        self.tasks: Dict[str, asyncio.Task] = {}

    # ---- database helpers ------------------------------------------------------------------------------------------------
    async def q(self, sql: str, **kw) -> List[Dict[str, Any]]:
        async with self.engine.begin() as c:
            r = await c.execute(text(sql), kw)
            return [dict(x._mapping) for x in r] if r.returns_rows else []

    async def one(self, sql: str, **kw) -> Optional[Dict[str, Any]]:
        rows = await self.q(sql, **kw)
        return rows[0] if rows else None

    async def settings(self) -> Dict[str, Any]:
        rows = await self.q("SELECT key, value FROM scn_settings")
        return {**DEFAULT_SETTINGS, **{r["key"]: r["value"] for r in rows}}

    # ---- the loop ---------------------------------------------------------------------------------------------------------
    async def loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception as e:  # noqa: BLE001 - the loop must survive a database hiccup
                log.warning("scenario executor: %s", e)
            await asyncio.sleep(POLL_S)

    async def tick(self) -> List[str]:
        """Requeue runs of dead workers, then claim what the concurrency limit allows. Returns the claimed run ids."""
        await self.q("UPDATE scn_runs SET status = 'queued', worker = NULL WHERE status = 'running' "
                     "AND (heartbeat IS NULL OR heartbeat < now() - make_interval(secs => :s))", s=STALE_S)
        for rid in [r for r, t in self.tasks.items() if t.done()]:
            self.tasks.pop(rid, None)
        st = await self.settings()
        claimed = []
        while True:
            busy = (await self.one("SELECT COUNT(*) AS n FROM scn_runs WHERE status = 'running'"))["n"]
            if busy >= int(st["max_concurrent_runs"]):
                break
            run = await self.one(
                "UPDATE scn_runs SET status = 'running', worker = :w, heartbeat = now(), started_at = COALESCE(started_at, now()) "
                "WHERE id = (SELECT id FROM scn_runs WHERE status = 'queued' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) "
                "RETURNING *", w=self.name)
            if not run:
                break
            claimed.append(run["id"])
            self.tasks[run["id"]] = asyncio.create_task(self.execute(run["id"]))
        return claimed

    # ---- one run ----------------------------------------------------------------------------------------------------------
    async def execute(self, rid: str) -> str:
        run = await self.one("SELECT * FROM scn_runs WHERE id = :r", r=rid)
        ver = await self.one("SELECT doc FROM scn_versions WHERE scenario_id = :s AND version = :v", s=run["scenario_id"], v=run["version"])
        doc = ver["doc"]
        dry = run["mode"] == "dry_run"
        st = await self.settings()
        if run["deadline"] is None:
            await self.q("UPDATE scn_runs SET deadline = now() + make_interval(secs => :t) WHERE id = :r", t=doc["timeout_s"], r=rid)
        if not dry:
            await self._scenario_status(run, M.RUNNING, "start")
        params = {p["name"]: p.get("default") for p in doc.get("parameters", [])}
        params.update(unseal(run["params"] or {}))
        secret_names = [p["name"] for p in doc.get("parameters", []) if p.get("secret")]
        rows = {r["idx"]: r for r in await self.q("SELECT * FROM scn_run_steps WHERE run_id = :r ORDER BY idx", r=rid)}
        # what later steps see of an earlier one: its output, and its result under "outcome" (an output may have its own "status")
        outputs: Dict[str, Any] = {rows[i]["step_id"]: {**(rows[i]["output"] or {}), "outcome": rows[i]["status"]}
                                   for i in rows if rows[i]["status"] not in ("pending", "running", "waiting")}
        hb = asyncio.create_task(self._heartbeat(rid))
        stop: Optional[str] = None                        # why the remaining steps are skipped
        try:
            for i, step in enumerate(doc["steps"]):
                row = rows.get(i)
                if row and row["status"] not in ("pending", "running", "waiting"):
                    if row["status"] in STEP_BAD and stop is None:
                        stop = f"step {step['id']} {row['status']}"
                    continue                                # finished before a restart or a person's decision
                if stop:
                    await self._step_done(rid, i, step, "skipped", None, [], f"not run: {stop}")
                    outputs[step["id"]] = {"outcome": "skipped"}
                    continue
                state = await self.one("SELECT cancel_requested, deadline < now() AS late FROM scn_runs WHERE id = :r", r=rid)
                if state["cancel_requested"]:
                    return await self._finish(rid, run, doc, "cancelled", outputs, "cancelled by a person")
                if state["late"]:
                    return await self._finish(rid, run, doc, "timed_out", outputs, f"the run took longer than {doc['timeout_s']} s")
                if row and row["status"] == "waiting":
                    return await self._park(rid)            # still waiting for the person (claimed again by accident)
                ctx = ST.Ctx(params=params, outputs=outputs, settings=st, dry_run=dry, secrets=secret_names)
                when = step.get("when")
                if when:
                    cond = AS.evaluate(when, {"params": params, "steps": outputs})
                    if cond["status"] != AS.PASSED:
                        await self._step_done(rid, i, step, "skipped", {"condition": cond}, [],
                                              f"condition not met: {cond['reason']}")
                        outputs[step["id"]] = {"outcome": "skipped"}
                        continue
                status = await self._run_step(rid, i, step, ctx, doc)
                if status == ST.WAITING:
                    return await self._park(rid)
                row_now = await self.one("SELECT status, output FROM scn_run_steps WHERE run_id = :r AND idx = :i", r=rid, i=i)
                outputs[step["id"]] = {**(row_now["output"] or {}), "outcome": row_now["status"]}
                if row_now["status"] in STEP_BAD:
                    stop = f"step {step['id']} {row_now['status']}"
            return await self._finish(rid, run, doc, None, outputs, None)
        except asyncio.CancelledError:
            await self._finish(rid, run, doc, "cancelled", outputs, "cancelled by a person")
            return "cancelled"
        except Exception as e:  # noqa: BLE001 - a bug or the database going away: the run says so, nothing is hidden
            log.exception("scenario run %s failed", rid)
            try:
                await self._finish(rid, run, doc, "error", outputs, f"the engine failed: {type(e).__name__}: {e}")
            except Exception:
                pass                                        # the database is gone: the heartbeat stops, another worker resumes
            return "error"
        finally:
            hb.cancel()

    async def _run_step(self, rid: str, i: int, step: Dict[str, Any], ctx: ST.Ctx, doc: Dict[str, Any]) -> str:
        t = ST.TYPES[step["type"]]
        retry = step.get("retry") or doc.get("retry") or {"max_attempts": 1, "delay_s": 0}
        await self.q("INSERT INTO scn_run_steps (run_id, idx, step_id, name, type, status, started_at) VALUES (:r, :i, :s, :n, :t, 'running', now()) "
                     "ON CONFLICT (run_id, idx) DO UPDATE SET status = 'running', started_at = now()",
                     r=rid, i=i, s=step["id"], n=step["name"], t=step["type"])
        status, output, results, err = AS.ERROR, None, [], None
        for attempt in range(1, retry["max_attempts"] + 1):
            await self.q("UPDATE scn_run_steps SET attempts = :a WHERE run_id = :r AND idx = :i", a=attempt, r=rid, i=i)
            t0 = time.perf_counter()
            try:
                act, output = await asyncio.wait_for(t.run(step["config"], ctx), step["timeout_s"])
            except asyncio.TimeoutError:
                act, output = AS.TIMED_OUT, {"error": f"no result within {step['timeout_s']} s"}
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - a step type's own failure is an error of that step
                act, output = AS.ERROR, {"error": f"{type(e).__name__}: {str(e)[:300]}"}
            dur = round((time.perf_counter() - t0) * 1000, 1)
            if act == ST.WAITING:
                await self.q("UPDATE scn_run_steps SET status = 'waiting' WHERE run_id = :r AND idx = :i", r=rid, i=i)
                return ST.WAITING
            if output is not None and "duration_ms" not in output:
                output["duration_ms"] = dur
            if act == AS.PASSED:
                data = dict(output or {})
                if step["type"] == "check":
                    data = {"params": ctx.params, "steps": ctx.outputs}
                results = AS.evaluate_all(step["assertions"], data)
                status = AS.outcome(results)
                if step["type"] == "health" and not step["assertions"]:
                    status = AS.PASSED if (output or {}).get("ok") else AS.FAILED
            else:
                status = act if act in AS.STATUSES else AS.ERROR
                results = AS.evaluate_all(step["assertions"], None, status)
            err = (output or {}).get("error") if status not in (AS.PASSED, AS.SKIPPED) else None
            if status not in (AS.FAILED, AS.ERROR, AS.TIMED_OUT) or attempt == retry["max_attempts"]:
                break
            await asyncio.sleep(retry["delay_s"])
        await self._step_done(rid, i, step, status, self._mask(output, ctx), results, err)
        return status

    def _mask(self, output: Any, ctx: ST.Ctx) -> Any:
        """Secret parameter values never land in stored outputs, reports or exports."""
        if output is None or not ctx.secrets:
            return output
        s = json.dumps(output, default=str)
        for name in ctx.secrets:
            v = ctx.params.get(name)
            if v not in (None, ""):
                s = s.replace(json.dumps(str(v))[1:-1], "••••")
        return json.loads(s)

    async def _step_done(self, rid, i, step, status, output, results, err, decided_by=None, note=None) -> None:
        await self.q(
            "INSERT INTO scn_run_steps (run_id, idx, step_id, name, type, status, started_at, finished_at, duration_ms, output, assertions, error, decided_by, note) "
            "VALUES (:r, :i, :s, :n, :t, :st, now(), now(), :d, CAST(:o AS JSONB), CAST(:a AS JSONB), :e, :by, :note) "
            "ON CONFLICT (run_id, idx) DO UPDATE SET status = :st, finished_at = now(), "
            "duration_ms = COALESCE(:d, EXTRACT(EPOCH FROM (now() - scn_run_steps.started_at)) * 1000), output = CAST(:o AS JSONB), "
            "assertions = CAST(:a AS JSONB), error = :e, decided_by = COALESCE(:by, scn_run_steps.decided_by), note = COALESCE(:note, scn_run_steps.note)",
            r=rid, i=i, s=step["id"], n=step["name"], t=step["type"], st=status, d=(output or {}).get("duration_ms"),
            o=json.dumps(output, default=str) if output is not None else None, a=json.dumps(results, default=str), e=err, by=decided_by, note=note)
        await self.q("UPDATE scn_runs SET current_step = :n WHERE id = :r", n=i + 1, r=rid)

    async def _park(self, rid: str) -> str:
        await self.q("UPDATE scn_runs SET status = 'waiting', worker = NULL WHERE id = :r", r=rid)
        return "waiting"

    async def _finish(self, rid, run, doc, forced: Optional[str], outputs, error: Optional[str]) -> str:
        if forced:                                         # a step interrupted by the end of the run is not left "running"
            await self.q("UPDATE scn_run_steps SET status = :st, finished_at = now(), error = COALESCE(error, :e) "
                         "WHERE run_id = :r AND status IN ('pending', 'running', 'waiting')",
                         st="cancelled" if forced == "cancelled" else forced, e=error, r=rid)
        steps = await self.q("SELECT status FROM scn_run_steps WHERE run_id = :r", r=rid)
        counts: Dict[str, int] = {}
        for s in steps:
            counts[s["status"]] = counts.get(s["status"], 0) + 1
        missing = len(doc["steps"]) - len(steps)
        if missing > 0:
            counts["skipped"] = counts.get("skipped", 0) + missing
        totals = {**{k: counts.get(k, 0) for k in ("passed", "failed", "skipped", "inconclusive", "error", "timed_out")},
                  "steps": len(doc["steps"])}
        expected = AS.evaluate_all(doc.get("expected") or [], totals, AS.SKIPPED if forced else AS.PASSED)
        if forced:
            status = forced
        elif any(counts.get(k) for k in ("error",)):
            status = "error"
        elif any(counts.get(k) for k in ("failed", "timed_out", "inconclusive")) or AS.outcome(expected) not in (AS.PASSED, AS.SKIPPED):
            status = "failed"
        else:
            status = "passed"
        await self.q("UPDATE scn_runs SET status = :st, finished_at = now(), worker = NULL, summary = CAST(:sm AS JSONB), "
                     "expected = CAST(:ex AS JSONB), error = :e WHERE id = :r",
                     st=status, sm=json.dumps(totals), ex=json.dumps(expected, default=str), e=error, r=rid)
        if run["mode"] != "dry_run":
            await self._scenario_status(run, {"passed": M.PASSED, "cancelled": M.CANCELLED}.get(status, M.FAILED),
                                        {"passed": "finish_passed", "cancelled": "finish_cancelled"}.get(status, "finish_failed"))
        if self.audit is not None:
            self.audit.write_audit_background(run.get("started_by"), run.get("started_by_name"), "scenario_run_finished",
                                              f"scenario #{run['scenario_id']} v{run['version']} run {rid} ({run['mode']}): {status}",
                                              severity="info" if status == "passed" else "warning", category="scenario",
                                              target=f"scenario {run['scenario_id']}", outcome=status, session_id=rid)
        return status

    async def _scenario_status(self, run, to: str, action: str) -> None:
        """The scenario follows its real runs: ready → running → passed / failed / cancelled. A transition that does not fit
        (someone archived it meanwhile) is left alone."""
        frm = M.TRANSITIONS[action][0]
        rows = await self.q("UPDATE scn_scenarios SET status = :to, updated_at = now() WHERE id = :s AND status = ANY(:f) RETURNING id",
                            to=to, s=run["scenario_id"], f=list(frm))
        if rows:
            await self.q("INSERT INTO scn_events (scenario_id, action, to_status, version, username, comment) VALUES (:s, :a, :to, :v, 'engine', :c)",
                         s=run["scenario_id"], a=action, to=to, v=run["version"], c=f"run {run['id']}")

    async def _heartbeat(self, rid: str) -> None:
        me = asyncio.current_task()
        while True:
            await asyncio.sleep(HEARTBEAT_S)
            try:
                r = await self.one("UPDATE scn_runs SET heartbeat = now() WHERE id = :r AND worker = :w RETURNING cancel_requested",
                                   r=rid, w=self.name)
            except Exception:  # noqa: BLE001 - the database is away: no heartbeat, another worker resumes the run later
                continue
            if r and r["cancel_requested"]:
                t = self.tasks.get(rid)
                if t is not None and t is not me and not t.done():
                    t.cancel()
                return

    # ---- a person's decision on a manual or approval step ----------------------------------------------------------------
    async def decide(self, rid: str, idx: int, user: Dict[str, Any], passed: bool, note: str, observed: Dict[str, Any]) -> Dict[str, Any]:
        run = await self.one("SELECT * FROM scn_runs WHERE id = :r", r=rid)
        if not run or run["status"] != "waiting":
            raise M.ModelError("this run is not waiting for a decision")
        row = await self.one("SELECT * FROM scn_run_steps WHERE run_id = :r AND idx = :i", r=rid, i=idx)
        if not row or row["status"] != "waiting":
            raise M.ModelError("this step is not waiting for a decision")
        doc = (await self.one("SELECT doc FROM scn_versions WHERE scenario_id = :s AND version = :v", s=run["scenario_id"], v=run["version"]))["doc"]
        step = doc["steps"][idx]
        if step["type"] == "approval" and user.get("role") != "admin":
            raise M.ModelError("only an administrator may approve this checkpoint")
        output = {"decision": "passed" if passed else "failed", "observed": observed or {}, "note": note or ""}
        results = AS.evaluate_all(step["assertions"], output)
        status = AS.outcome(results) if passed else AS.FAILED
        await self._step_done(rid, idx, step, status, output, results, None if passed else (note or "marked failed by a person"),
                              decided_by=user.get("username"), note=note)
        await self.q("UPDATE scn_runs SET status = 'queued' WHERE id = :r AND status = 'waiting'", r=rid)
        return {"status": status, "assertions": results}

    async def cancel(self, rid: str) -> str:
        run = await self.one("UPDATE scn_runs SET cancel_requested = TRUE WHERE id = :r AND status IN ('queued', 'running', 'waiting') RETURNING status",
                             r=rid)
        if not run:
            raise M.ModelError("this run has already finished")
        if run["status"] in ("queued", "waiting"):           # nobody executes it right now: finish it here
            full = await self.one("SELECT * FROM scn_runs WHERE id = :r", r=rid)
            doc = (await self.one("SELECT doc FROM scn_versions WHERE scenario_id = :s AND version = :v",
                                  s=full["scenario_id"], v=full["version"]))["doc"]
            await self.q("UPDATE scn_run_steps SET status = 'cancelled', finished_at = now() WHERE run_id = :r AND status IN ('waiting', 'running')", r=rid)
            return await self._finish(rid, full, doc, "cancelled", {}, "cancelled by a person")
        t = self.tasks.get(rid)
        if t is not None and not t.done():
            t.cancel()
        return "cancelling"

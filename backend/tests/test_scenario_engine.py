"""Scenario Lab end to end on a real PostgreSQL, through the HTTP API, with a local HTTP service as the system under test:

  lifecycle with four eyes, a real run (HTTP and health steps, assertions, a check step across steps, a manual step that
  parks the run until a person decides), retry, step timeout, run deadline, cancel, recovery of a run whose worker died,
  dry run, idempotency, hosts not on the allow-list, secret parameters never stored, run comparison, version comparison,
  reports from the stored run.
"""
import asyncio
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("JWT_SECRET", "x")
from pg_helper import TempPg  # noqa: E402

_pg = TempPg()
pytestmark = pytest.mark.skipif(not _pg.url, reason="no PostgreSQL available")
os.environ.setdefault("DATABASE_URL", _pg.url or "postgresql+asyncpg://x:y@127.0.0.1:1/z")

HITS = {"flaky": 0, "seen_auth": []}


class _H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, body):
        b = json.dumps(body).encode()
        self.send_response(code); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):  # noqa: N802
        HITS["seen_auth"].append(self.headers.get("authorization"))
        if self.path == "/health":
            return self._json(200, {"status": "up"})
        if self.path == "/orders":
            return self._json(200, {"total": 3, "items": [{"id": 1, "amount": 12.5}, {"id": 2, "amount": 7}, {"id": 3, "amount": 30}]})
        if self.path == "/flaky":
            HITS["flaky"] += 1
            return self._json(503 if HITS["flaky"] < 3 else 200, {"try": HITS["flaky"]})
        if self.path == "/slow":
            time.sleep(2.5)
            return self._json(200, {})
        if self.path == "/redirect":
            self.send_response(302); self.send_header("location", "http://elsewhere.invalid/"); self.end_headers(); return
        return self._json(404, {"error": "no"})


@pytest.fixture(scope="module")
def http():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def teardown_module(_):
    _pg.stop()


OWNER = {"user_id": 2, "username": "olga", "role": "user"}
REVIEWER = {"user_id": 1, "username": "admin", "role": "admin"}
STRANGER = {"user_id": 3, "username": "sam", "role": "user"}


@pytest.fixture
def env(http):
    """The API on its own app, the real database, an executor we drive by hand (no background loop)."""
    import httpx
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool
    from sqlalchemy import text
    import auth
    from scenarios import api, wiring, executor as EX
    from models import Base, User

    eng = create_async_engine(_pg.url, poolclass=NullPool)
    who = {"u": OWNER}
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[auth.get_current_user] = lambda: who["u"]
    import deps
    app.dependency_overrides[deps.require_admin] = lambda: who["u"] if who["u"]["role"] == "admin" else (_ for _ in ()).throw(Exception("403"))

    async def prep():
        async with eng.begin() as c:
            await c.run_sync(Base.metadata.create_all)
            await c.execute(text("DROP TABLE IF EXISTS scn_run_steps, scn_runs, scn_events, scn_versions, scn_scenarios, scn_settings CASCADE"))
        from sqlalchemy.ext.asyncio import async_sessionmaker
        async with async_sessionmaker(eng)() as db:
            for u in (REVIEWER, OWNER, STRANGER):
                if not await db.get(User, u["user_id"]):
                    db.add(User(id=u["user_id"], username=u["username"], password_hash="x", role=u["role"]))
            await db.commit()
        assert await wiring.setup(eng, None)
        await api.executor.q("INSERT INTO scn_settings (key, value) VALUES ('allowed_hosts', CAST(:v AS JSONB))", v=json.dumps([http]))
    asyncio.run(prep())

    class Env:
        base = f"http://{http}"
        ex = api.executor

        def as_(self, u):
            who["u"] = u
            return self

        def call(self, method, path, body=None):
            async def go():
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                    r = await c.request(method, "/api/scenarios" + path, json=body)
                    return r.status_code, (r.json() if "json" in r.headers.get("content-type", "") else r.text)
            return asyncio.run(go())

        def drive(self, rid, until=("passed", "failed", "error", "cancelled", "timed_out", "waiting"), limit=30.0):
            """Run the executor (claims, steps) in this test until the run reaches one of `until`."""
            async def go():
                ex = EX.Executor(eng, None, name="test-worker")
                api.executor = ex
                t0 = time.monotonic()
                while time.monotonic() - t0 < limit:
                    await ex.tick()
                    if ex.tasks:
                        await asyncio.gather(*ex.tasks.values(), return_exceptions=True)
                    st = (await ex.one("SELECT status FROM scn_runs WHERE id = :r", r=rid))["status"]
                    if st in until:
                        return st
                    await asyncio.sleep(0.05)
                return "stuck"
            return asyncio.run(go())
    yield Env()
    asyncio.run(eng.dispose())


def scenario_doc(base, **kw):
    d = {"category": "smoke", "tags": ["api"], "priority": "high", "timeout_s": 60,
         "parameters": [{"name": "base_url", "default": base}],
         "preconditions": ["The test service is running"],
         "steps": [
             {"id": "health", "name": "Service is up", "type": "health", "config": {"url": "${base_url}/health"}},
             {"id": "orders", "name": "Orders API", "type": "http",
              "config": {"method": "GET", "url": "${base_url}/orders", "headers": {"Authorization": "Bearer ${token}", "X-Base": "${base_url}"}},
              "assertions": [{"id": "st", "target": "status", "op": "eq", "expected": 200},
                             {"id": "n", "target": "body.total", "op": "eq", "expected": 3},
                             {"id": "amt", "target": "body.items[0].amount", "op": "between", "expected": [10, 15]},
                             {"id": "fast", "target": "duration_ms", "op": "lt", "expected": 5000},
                             {"id": "opt", "target": "body.items[9].amount", "op": "gt", "expected": 0, "required": False}]},
             {"id": "cmp", "name": "Count matches the list", "type": "check", "config": {},
              "assertions": [{"id": "len", "target": "steps.orders.body.items", "op": "length_eq", "expected": 3},
                             {"id": "code", "target": "steps.orders.status", "op": "eq", "expected": 200},       # the step's own output
                             {"id": "res", "target": "steps.orders.outcome", "op": "eq", "expected": "passed"}]},  # its result
             {"id": "look", "name": "Look at the dashboard", "type": "manual",
              "config": {"instructions": "Open the dashboard: are 3 orders shown?", "observe": ["orders shown"]},
              "assertions": [{"id": "shown", "target": "observed.orders shown", "op": "eq", "expected": 3}]},
         ],
         "expected": [{"id": "nofail", "target": "failed", "op": "eq", "expected": 0}]}
    d.update(kw)
    return d


def approve(env, sid):
    env.as_(OWNER)
    assert env.call("POST", f"/{sid}/actions/submit", {})[0] == 200
    env.as_(REVIEWER)
    st, b = env.call("POST", f"/{sid}/actions/approve", {"comment": "looks right"})
    assert st == 200, b
    env.as_(OWNER)
    st, b = env.call("POST", f"/{sid}/actions/mark_ready", {})
    assert st == 200 and b["scenario"]["status"] == "ready", b


def test_full_cycle_with_a_manual_step(env):
    doc = scenario_doc(env.base)
    doc["parameters"].append({"name": "token", "secret": True})
    bad = json.loads(json.dumps(doc)); bad["parameters"][1]["default"] = "oops"
    assert env.as_(OWNER).call("POST", "", {"name": "x", "doc": bad})[0] == 422, "a secret parameter has no default"
    st, b = env.as_(OWNER).call("POST", "", {"name": "Order flow smoke test", "doc": doc})
    assert st == 201, b
    sid = b["scenario"]["id"]
    assert b["scenario"]["status"] == "draft" and b["actions"] == ["submit", "archive"]
    assert env.call("POST", f"/{sid}/runs", {"mode": "execute"})[0] == 409, "a draft cannot run for real"
    assert env.as_(STRANGER).call("PUT", f"/{sid}", {"name": "x", "doc": {}, "lock_version": 1})[0] == 403
    env.as_(OWNER).call("POST", f"/{sid}/actions/submit", {})
    assert env.as_(OWNER).call("POST", f"/{sid}/actions/approve", {})[0] == 403, "the owner cannot approve"
    env.as_(REVIEWER).call("POST", f"/{sid}/actions/approve", {})
    env.as_(OWNER).call("POST", f"/{sid}/actions/mark_ready", {})

    assert env.call("POST", f"/{sid}/runs", {"mode": "execute"})[0] == 422, "the secret's value is required for a real run"
    st, run = env.call("POST", f"/{sid}/runs", {"mode": "execute", "params": {"token": "s3cr3t-T0KEN"}})
    assert st == 201 and run["run"]["status"] == "queued"
    raw = asyncio.run(env.ex.one("SELECT params::text AS p FROM scn_runs WHERE id = :r", r=run["run"]["id"]))["p"]
    assert "s3cr3t-T0KEN" not in raw and "$enc" in raw, "stored encrypted"
    rid = run["run"]["id"]
    assert env.call("POST", f"/{sid}/runs", {"mode": "execute", "params": {"token": "x"}})[0] == 409, "one real run of a scenario at a time"
    assert env.drive(rid) == "waiting"
    d = env.call("GET", f"/runs/{rid}")[1]
    assert [s["status"] for s in d["steps"]] == ["passed", "passed", "passed", "waiting"]
    orders = d["steps"][1]
    assert {a["id"]: a["status"] for a in orders["assertions"]} == {"st": "passed", "n": "passed", "amt": "passed", "fast": "passed",
                                                                    "opt": "inconclusive"}
    assert env.call("GET", f"/{sid}")[1]["scenario"]["status"] == "running"

    assert env.as_(STRANGER).call("POST", f"/runs/{rid}/steps/3/decide", {"passed": True})[0] == 403
    st, res = env.as_(OWNER).call("POST", f"/runs/{rid}/steps/3/decide", {"passed": True, "note": "3 shown", "observed": {"orders shown": 3}})
    assert st == 200 and res["status"] == "passed"
    assert env.drive(rid) == "passed"
    d = env.call("GET", f"/runs/{rid}")[1]
    assert d["run"]["summary"]["passed"] == 4 and d["run"]["expected"][0]["status"] == "passed"
    assert d["steps"][3]["decided_by"] == "olga"
    assert env.call("GET", f"/{sid}")[1]["scenario"]["status"] == "passed"

    # the secret never lands in what is stored, shown or exported; it did reach the service
    assert "Bearer s3cr3t-T0KEN" in HITS["seen_auth"]
    blob = json.dumps(d)
    assert "s3cr3t-T0KEN" not in blob and d["run"]["params"] == {"token": "••••"}
    for fmt in ("json", "csv", "html"):
        st, rep = env.call("GET", f"/runs/{rid}/report?fmt={fmt}")
        assert st == 200 and "s3cr3t-T0KEN" not in (rep if isinstance(rep, str) else json.dumps(rep))
    html = env.call("GET", f"/runs/{rid}/report?fmt=html")[1]
    assert "Order flow smoke test" in html and "passed" in html and "SHA-256" in html
    csv_ = env.call("GET", f"/runs/{rid}/report?fmt=csv")[1]
    assert csv_.count("\n") >= 8 and "body.total" in csv_


def test_failure_stops_the_run_and_is_never_a_pass(env):
    doc = scenario_doc(env.base, steps=[
        {"id": "orders", "type": "http", "config": {"url": "${base_url}/orders"},
         "assertions": [{"id": "n", "target": "body.total", "op": "eq", "expected": 99}]},
        {"id": "after", "type": "check", "config": {}, "assertions": [{"target": "params.base_url", "op": "exists"}]}])
    sid = env.as_(OWNER).call("POST", "", {"name": "Wrong expectation", "doc": doc})[1]["scenario"]["id"]
    approve(env, sid)
    rid = env.call("POST", f"/{sid}/runs", {"mode": "execute"})[1]["run"]["id"]
    assert env.drive(rid) == "failed"
    d = env.call("GET", f"/runs/{rid}")[1]
    assert [s["status"] for s in d["steps"]] == ["failed", "skipped"]
    a = d["steps"][0]["assertions"][0]
    assert a["actual"] == 3 and a["expected"] == 99 and a["reason"] == "expected: equals 99"
    assert "not run: step orders failed" in d["steps"][1]["error"]
    assert env.call("GET", f"/{sid}")[1]["scenario"]["status"] == "failed"


def test_retry_timeout_and_deadline(env):
    HITS["flaky"] = 0
    doc = scenario_doc(env.base, steps=[
        {"id": "flaky", "type": "http", "config": {"url": "${base_url}/flaky"}, "retry": {"max_attempts": 3, "delay_s": 0},
         "assertions": [{"target": "status", "op": "eq", "expected": 200}]},
        {"id": "slow", "type": "http", "config": {"url": "${base_url}/slow"}, "timeout_s": 1,
         "assertions": [{"target": "status", "op": "eq", "expected": 200}]}])
    sid = env.as_(OWNER).call("POST", "", {"name": "Flaky and slow", "doc": doc})[1]["scenario"]["id"]
    rid = env.call("POST", f"/{sid}/runs", {"mode": "dry_run"})[1]["run"]["id"]
    assert env.drive(rid) == "passed", "dry run: nothing is called, every step is walked through"
    d = env.call("GET", f"/runs/{rid}")[1]
    assert [s["status"] for s in d["steps"]] == ["skipped", "skipped"] and HITS["flaky"] == 0
    assert env.call("GET", f"/{sid}")[1]["scenario"]["status"] == "draft", "a dry run changes nothing"

    approve(env, sid)
    rid = env.call("POST", f"/{sid}/runs", {"mode": "execute"})[1]["run"]["id"]
    assert env.drive(rid) == "failed"
    d = env.call("GET", f"/runs/{rid}")[1]
    assert d["steps"][0]["status"] == "passed" and d["steps"][0]["attempts"] == 3, "passed on the third try"
    assert d["steps"][1]["status"] == "timed_out" and d["steps"][1]["assertions"][0]["status"] == "timed_out"

    doc2 = scenario_doc(env.base, timeout_s=1, steps=[{"id": "w", "type": "wait", "config": {"seconds": 1.5}},
                                                       {"id": "x", "type": "check", "config": {}}])
    sid2 = env.call("POST", "", {"name": "Too long overall", "doc": doc2})[1]["scenario"]["id"]
    approve(env, sid2)
    rid2 = env.call("POST", f"/{sid2}/runs", {"mode": "execute"})[1]["run"]["id"]
    assert env.drive(rid2) == "timed_out"


def test_cancel_and_recovery_of_a_dead_worker(env):
    doc = scenario_doc(env.base, steps=[{"id": "h", "type": "health", "config": {"url": "${base_url}/health"}},
                                        {"id": "m", "type": "manual", "config": {"instructions": "wait for me"}}])
    sid = env.as_(OWNER).call("POST", "", {"name": "Cancel me", "doc": doc})[1]["scenario"]["id"]
    approve(env, sid)
    rid = env.call("POST", f"/{sid}/runs", {"mode": "execute"})[1]["run"]["id"]
    assert env.drive(rid) == "waiting"
    assert env.as_(STRANGER).call("POST", f"/runs/{rid}/cancel")[0] == 403
    st, b = env.as_(OWNER).call("POST", f"/runs/{rid}/cancel")
    assert st == 200 and b["status"] == "cancelled"
    d = env.call("GET", f"/runs/{rid}")[1]
    assert d["run"]["status"] == "cancelled" and d["steps"][1]["status"] == "cancelled"
    assert env.call("GET", f"/{sid}")[1]["scenario"]["status"] == "cancelled"
    assert env.call("POST", f"/runs/{rid}/cancel")[0] == 409, "a finished run cannot be cancelled again"

    # a run held by a worker that died: its heartbeat is old, another worker resumes it, the finished step is not repeated
    rid = env.call("POST", f"/{sid}/runs", {"mode": "dry_run"})[1]["run"]["id"]

    async def die():
        await env.ex.q("UPDATE scn_runs SET status = 'running', worker = 'dead:1', heartbeat = now() - interval '5 minutes', started_at = now() WHERE id = :r", r=rid)
        await env.ex.q("INSERT INTO scn_run_steps (run_id, idx, step_id, name, type, status, attempts, output) VALUES (:r, 0, 'h', 'h', 'health', 'passed', 1, '{\"done\": true}')", r=rid)
    asyncio.run(die())
    assert env.drive(rid) == "passed"
    d = env.call("GET", f"/runs/{rid}")[1]
    assert d["steps"][0]["output"] == {"done": True} and d["steps"][0]["attempts"] == 1, "the finished step was kept, not rerun"


def test_idempotency_allow_list_and_redirects(env):
    doc = scenario_doc(env.base, steps=[{"id": "out", "type": "http", "config": {"url": "https://not-allowed.example.org/x"}}])
    sid = env.as_(OWNER).call("POST", "", {"name": "Outside the list", "doc": doc})[1]["scenario"]["id"]
    approve(env, sid)
    a = env.call("POST", f"/{sid}/runs", {"mode": "execute", "idempotency_key": "nightly-2026-12-26"})[1]
    b = env.call("POST", f"/{sid}/runs", {"mode": "execute", "idempotency_key": "nightly-2026-12-26"})[1]
    assert a["run"]["id"] == b["run"]["id"], "the same key returns the same run"
    assert env.drive(a["run"]["id"]) == "error"
    d = env.call("GET", f"/runs/{a['run']['id']}")[1]
    assert "not on the list of hosts" in d["steps"][0]["error"]

    doc = scenario_doc(env.base, steps=[{"id": "r", "type": "http", "config": {"url": "${base_url}/redirect"},
                                         "assertions": [{"target": "status", "op": "eq", "expected": 302}, {"target": "redirect", "op": "contains", "expected": "elsewhere"}]}])
    sid = env.call("POST", "", {"name": "Redirect", "doc": doc})[1]["scenario"]["id"]
    rid = env.call("POST", f"/{sid}/runs", {"mode": "execute"})
    assert rid[0] == 409
    approve(env, sid)
    rid = env.call("POST", f"/{sid}/runs", {"mode": "execute"})[1]["run"]["id"]
    assert env.drive(rid) == "passed", "a redirect is reported, never followed"
    assert env.call("POST", f"/{sid}/runs", {"mode": "execute", "params": {"nope": 1}})[0] == 422


def test_versions_edits_and_comparison(env):
    sid = env.as_(OWNER).call("POST", "", {"name": "Versioned", "doc": scenario_doc(env.base)})[1]["scenario"]["id"]
    approve(env, sid)
    sc = env.call("GET", f"/{sid}")[1]
    rid1 = env.call("POST", f"/{sid}/runs", {"mode": "dry_run"})[1]["run"]["id"]
    env.drive(rid1)
    new = scenario_doc(env.base, timeout_s=120)
    new["steps"] = new["steps"][:2]
    st, b = env.call("PUT", f"/{sid}", {"name": "Versioned", "doc": new, "lock_version": sc["scenario"]["lock_version"], "note": "shorter"})
    assert st == 200 and b["scenario"]["status"] == "draft" and b["scenario"]["current_version"] == 2
    assert b["scenario"]["approved_version"] == 1, "what was approved stays approved and is what real runs use"
    assert env.call("PUT", f"/{sid}", {"name": "x", "doc": new, "lock_version": sc["scenario"]["lock_version"]})[0] == 409, "stale edit refused"
    ch = env.call("GET", f"/{sid}/versions/compare?a=1&b=2")[1]["changes"]
    assert {"where": "timeout_s", "change": "changed", "before": 60, "after": 120} in ch
    assert any(c["where"] == "step look" and c["change"] == "removed" for c in ch)
    rid2 = env.call("POST", f"/{sid}/runs", {"mode": "dry_run"})[1]["run"]["id"]
    env.drive(rid2)
    cmp_ = env.call("GET", f"/runs/compare?a={rid1}&b={rid2}")[1]
    assert cmp_["same_version"] is False and any(s["step_id"] == "look" and s["b"] is None for s in cmp_["steps"])
    st, b = env.call("POST", f"/{sid}/duplicate")
    assert st == 201 and b["scenario"]["name"] == "Versioned (copy)" and b["scenario"]["status"] == "draft"
    ev = [e["action"] for e in env.call("GET", f"/{sid}")[1]["events"]]
    assert ev[:2] == ["new_version", "mark_ready"] and "approve" in ev and "create" in ev


def test_settings_are_for_administrators_and_checked(env):
    env.as_(REVIEWER)
    st, b = env.call("PUT", "/settings/current", {"allowed_hosts": ["api.example.com", "*.corp.example", "db:8443"], "max_concurrent_runs": 2})
    assert st == 200 and b["allowed_hosts"] == ["*.corp.example", "api.example.com", "db:8443"]
    assert env.call("PUT", "/settings/current", {"allowed_hosts": ["*"]})[0] == 422
    assert env.call("PUT", "/settings/current", {"allowed_hosts": ["http://x/y"]})[0] == 422

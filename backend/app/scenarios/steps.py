"""Step types: what a scenario step can do. Each type cleans its configuration when a scenario is saved and runs it.

Only types that can be run safely are offered. Nothing here runs code or shell commands written by a user:

    manual    a person does something and records the result (passed / failed, a note, observed values)
    approval  an administrator confirms before the run goes on
    http      one HTTP request to a host on the administrators' allow-list (no redirects followed, response capped)
    health    an HTTP GET that must answer 2xx (also only to allow-listed hosts)
    wait      a pause
    check     no action: assertions over the parameters and the outputs of earlier steps (compare values across steps)

`run` returns (status, output). status is "passed" (the action itself worked; the assertions decide the step), "waiting"
(a person must act), "error" (the action could not be done; output says why). Timeouts are enforced by the executor.

A product can add a type with `register(name, StepType(...))`; the executor treats it like the built-in ones.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

WAITING = "waiting"
MAX_BODY = 1024 * 1024                  # bytes of an HTTP response kept for assertions
_PARAM = re.compile(r"\$\{([A-Za-z][A-Za-z0-9_-]{0,39})\}")


@dataclass
class Ctx:
    """What a running step can see: the parameters, the outputs of earlier steps, the settings, and who runs it."""
    params: Dict[str, Any]
    outputs: Dict[str, Any]
    settings: Dict[str, Any]
    dry_run: bool = False
    secrets: List[str] = field(default_factory=list)


@dataclass
class StepType:
    label: str
    description: str
    clean: Callable[[Dict[str, Any]], Dict[str, Any]]
    run: Callable[[Dict[str, Any], Ctx], Awaitable[Tuple[str, Dict[str, Any]]]]
    default_timeout: int = 60
    needs_person: bool = False
    fields: List[Dict[str, Any]] = field(default_factory=list)     # for the editor: name, label, kind, options


def substitute(v: Any, params: Dict[str, Any]) -> Any:
    """${name} in every text of a configuration is replaced by the parameter's value (unknown names are left as they are)."""
    if isinstance(v, str):
        return _PARAM.sub(lambda m: str(params[m.group(1)]) if m.group(1) in params else m.group(0), v)
    if isinstance(v, list):
        return [substitute(x, params) for x in v]
    if isinstance(v, dict):
        return {k: substitute(x, params) for k, x in v.items()}
    return v


def host_allowed(url: str, allowed: List[str]) -> Optional[str]:
    """Why `url` may not be requested, or None. Allowed entries: "host", "host:port" or "*.domain" (sub-domains)."""
    try:
        u = urlsplit(url)
    except ValueError:
        return "not a valid address"
    if u.scheme not in ("http", "https"):
        return "only http and https addresses"
    host = (u.hostname or "").lower()
    if not host:
        return "the address has no host"
    if u.username or u.password:
        return "credentials in the address are not allowed (use a header)"
    port = u.port or (443 if u.scheme == "https" else 80)
    for a in allowed or []:
        a = str(a).strip().lower()
        if not a:
            continue
        ah, _, ap = a.partition(":") if not a.startswith("[") else (a, "", "")
        if ap and str(port) != ap:
            continue
        if ah == host or (ah.startswith("*.") and host.endswith(ah[1:])):
            return None
    return f"{host} is not on the list of hosts scenarios may call (Configuration › Scenario Lab)"


# ---- manual / approval ----------------------------------------------------------------------------------------------------
def _clean_manual(c: Dict[str, Any]) -> Dict[str, Any]:
    instr = str(c.get("instructions") or "").strip()
    if not instr:
        raise ValueError("instructions are required: what should the person do and check?")
    return {"instructions": instr[:4000], "observe": [str(x)[:60] for x in (c.get("observe") or [])][:20]}


async def _run_person(c: Dict[str, Any], ctx: Ctx) -> Tuple[str, Dict[str, Any]]:
    if ctx.dry_run:
        return "skipped", {"note": "dry run: a person would be asked here"}
    return WAITING, {}


def _clean_approval(c: Dict[str, Any]) -> Dict[str, Any]:
    return {"question": str(c.get("question") or "Approve to continue?")[:1000]}


# ---- http / health ----------------------------------------------------------------------------------------------------------
METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE")


def _clean_http(c: Dict[str, Any]) -> Dict[str, Any]:
    url = str(c.get("url") or "").strip()
    if not url or len(url) > 2000:
        raise ValueError("an address (url) is required")
    if not _PARAM.match(url) and urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("only http and https addresses (or a parameter such as ${base_url}/path)")
    method = str(c.get("method") or "GET").upper()
    if method not in METHODS:
        raise ValueError(f"method must be one of {', '.join(METHODS)}")
    headers = c.get("headers") or {}
    if not isinstance(headers, dict) or len(headers) > 30:
        raise ValueError("headers must be an object of at most 30 entries")
    body = c.get("body")
    if body is not None and len(json.dumps(body, default=str)) > 256 * 1024:
        raise ValueError("the body may be at most 256 KB")
    return {"method": method, "url": url, "headers": {str(k)[:100]: str(v)[:2000] for k, v in headers.items()}, "body": body}


async def _run_http(c: Dict[str, Any], ctx: Ctx) -> Tuple[str, Dict[str, Any]]:
    cfg = substitute(c, ctx.params)
    why = host_allowed(cfg["url"], ctx.settings.get("allowed_hosts") or [])
    if why:
        return "error", {"error": why}
    if ctx.dry_run:
        return "skipped", {"note": f"dry run: would {cfg['method']} {cfg['url']}"}
    import httpx
    kw: Dict[str, Any] = {"headers": cfg["headers"]}
    if cfg.get("body") is not None:
        kw["json" if isinstance(cfg["body"], (dict, list)) else "content"] = cfg["body"] if isinstance(cfg["body"], (dict, list)) else str(cfg["body"])
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(follow_redirects=False, verify=bool(ctx.settings.get("verify_tls", True)), trust_env=False) as cl:
            async with cl.stream(cfg["method"], cfg["url"], **kw) as r:
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > MAX_BODY:
                        break
                truncated = len(buf) > MAX_BODY
                raw = bytes(buf[:MAX_BODY]).decode(r.encoding or "utf-8", "replace")
                ms = round((time.perf_counter() - t0) * 1000, 1)
                body: Any = raw
                if "json" in (r.headers.get("content-type") or "") and not truncated:
                    try:
                        body = json.loads(raw)
                    except ValueError:
                        pass
                return "passed", {"status": r.status_code, "headers": dict(r.headers), "body": body, "duration_ms": ms,
                                  "truncated": truncated, "redirect": r.headers.get("location") if r.is_redirect else None}
    except httpx.TimeoutException:
        return "error", {"error": "no answer in time", "duration_ms": round((time.perf_counter() - t0) * 1000, 1)}
    except httpx.HTTPError as e:
        return "error", {"error": f"{type(e).__name__}: {str(e)[:300]}", "duration_ms": round((time.perf_counter() - t0) * 1000, 1)}


def _clean_health(c: Dict[str, Any]) -> Dict[str, Any]:
    out = _clean_http({"url": c.get("url"), "method": "GET"})
    return {"url": out["url"]}


async def _run_health(c: Dict[str, Any], ctx: Ctx) -> Tuple[str, Dict[str, Any]]:
    st, out = await _run_http({"method": "GET", "url": c["url"], "headers": {}, "body": None}, ctx)
    if st == "passed":
        out = {"status": out["status"], "ok": 200 <= out["status"] < 300, "duration_ms": out["duration_ms"]}
    return st, out


# ---- wait / check -------------------------------------------------------------------------------------------------------------
def _clean_wait(c: Dict[str, Any]) -> Dict[str, Any]:
    try:
        s = float(c.get("seconds", 5))
    except (TypeError, ValueError):
        raise ValueError("seconds must be a number")
    if not 0 <= s <= 3600:
        raise ValueError("seconds must be between 0 and 3600")
    return {"seconds": s}


async def _run_wait(c: Dict[str, Any], ctx: Ctx) -> Tuple[str, Dict[str, Any]]:
    if ctx.dry_run:
        return "skipped", {"note": f"dry run: would wait {c['seconds']:g} s"}
    await asyncio.sleep(c["seconds"])
    return "passed", {"waited_s": c["seconds"]}


def _clean_check(c: Dict[str, Any]) -> Dict[str, Any]:
    return {}


async def _run_check(c: Dict[str, Any], ctx: Ctx) -> Tuple[str, Dict[str, Any]]:
    return "passed", {"params": {k: ("••••" if k in ctx.secrets else v) for k, v in ctx.params.items()}, "steps": ctx.outputs}


TYPES: Dict[str, StepType] = {
    "manual": StepType("Manual verification", "A person does something and records what they saw.", _clean_manual, _run_person,
                       default_timeout=86400, needs_person=True,
                       fields=[{"name": "instructions", "label": "What to do and check", "kind": "text"},
                               {"name": "observe", "label": "Values the person writes down", "kind": "list"}]),
    "approval": StepType("Approval checkpoint", "An administrator confirms before the run goes on.", _clean_approval, _run_person,
                         default_timeout=86400, needs_person=True, fields=[{"name": "question", "label": "Question", "kind": "line"}]),
    "http": StepType("HTTP request", "One request to an allow-listed host; status, headers, body and duration can be checked.",
                     _clean_http, _run_http, default_timeout=30,
                     fields=[{"name": "method", "label": "Method", "kind": "choice", "options": list(METHODS)},
                             {"name": "url", "label": "Address", "kind": "line"},
                             {"name": "headers", "label": "Headers (JSON)", "kind": "json"},
                             {"name": "body", "label": "Body (JSON or text)", "kind": "json"}]),
    "health": StepType("Service health check", "GET an address; ok when it answers 2xx.", _clean_health, _run_health, default_timeout=15,
                       fields=[{"name": "url", "label": "Address", "kind": "line"}]),
    "wait": StepType("Wait", "Pause before the next step.", _clean_wait, _run_wait, default_timeout=3700,
                     fields=[{"name": "seconds", "label": "Seconds", "kind": "number"}]),
    "check": StepType("Check values", "No action: assertions over parameters and earlier outputs (params.x, steps.s1.body.y, steps.s1.outcome).",
                      _clean_check, _run_check, default_timeout=5),
}


def register(name: str, t: StepType) -> None:
    """A product's own step type. It must be safe to run inside the backend: no user-written code, no shell."""
    if not re.match(r"^[a-z][a-z0-9_]{1,30}$", name) or name in TYPES:
        raise ValueError(f"bad or duplicate step type {name!r}")
    TYPES[name] = t


def catalog() -> List[Dict[str, Any]]:
    return [{"type": k, "label": t.label, "description": t.description, "needs_person": t.needs_person,
             "default_timeout": t.default_timeout, "fields": t.fields} for k, t in TYPES.items()]

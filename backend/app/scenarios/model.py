"""The scenario model: what a scenario document may contain, and which lifecycle changes are allowed by whom.

A scenario has a row (name, owner, status, current version ...) and versions. A version is an immutable JSON document:

    {
      "description": "...", "category": "...", "tags": [...], "priority": "low|normal|high|critical",
      "preconditions": ["text", ...],                 # shown to the person who runs it; checked by manual or health steps
      "parameters": [{"name": "base_url", "default": "https://...", "description": "..."}],
      "timeout_s": 600,                               # the whole run
      "retry": {"max_attempts": 1, "delay_s": 5},     # per step, unless the step says otherwise
      "steps": [ {step}, ... ],
      "expected": [ {assertion on the run's totals}, ... ]   # e.g. {"target": "failed", "op": "eq", "expected": 0}
    }

A step: {"id": "s1", "name": "...", "type": <steps.TYPES>, "config": {...}, "assertions": [...], "timeout_s": 30,
         "retry": {...}, "when": {assertion on earlier outputs} (optional: run the step only if it passes), "notes": "..."}

Lifecycle (STATUSES / TRANSITIONS below). Edits are only possible in draft; editing a scenario that is past draft starts a new
draft version and takes it back to draft. Approval is by an administrator who did not write the version (four eyes).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import assertions as AS

DRAFT, IN_REVIEW, APPROVED, READY, RUNNING, PASSED, FAILED, CANCELLED, ARCHIVED = (
    "draft", "in_review", "approved", "ready", "running", "passed", "failed", "cancelled", "archived")
STATUSES = (DRAFT, IN_REVIEW, APPROVED, READY, RUNNING, PASSED, FAILED, CANCELLED, ARCHIVED)
PRIORITIES = ("low", "normal", "high", "critical")

# action -> (allowed from, goes to, who may)   who: "editor" = owner or administrator; "approver" = administrator, not the
# author of the current version; "system" = only the executor
TRANSITIONS: Dict[str, Tuple[Tuple[str, ...], str, str]] = {
    "submit":          ((DRAFT,), IN_REVIEW, "editor"),
    "request_changes": ((IN_REVIEW,), DRAFT, "approver"),
    "approve":         ((IN_REVIEW,), APPROVED, "approver"),
    "mark_ready":      ((APPROVED, PASSED, FAILED, CANCELLED), READY, "editor"),
    "start":           ((READY, PASSED, FAILED, CANCELLED), RUNNING, "system"),
    "finish_passed":   ((RUNNING,), PASSED, "system"),
    "finish_failed":   ((RUNNING,), FAILED, "system"),
    "finish_cancelled": ((RUNNING,), CANCELLED, "system"),
    "archive":         ((DRAFT, IN_REVIEW, APPROVED, READY, PASSED, FAILED, CANCELLED), ARCHIVED, "editor"),
    "restore":         ((ARCHIVED,), DRAFT, "editor"),
}
RUNNABLE = (READY, PASSED, FAILED, CANCELLED)       # a real run needs an approved scenario made ready
EDITABLE = (DRAFT,)


class ModelError(ValueError):
    def __init__(self, message: str, field: str = ""):
        super().__init__(message)
        self.message, self.field = message, field


def can(action: str, status: str, user: Dict[str, Any], scenario: Dict[str, Any], version_author: Optional[int] = None) -> Optional[str]:
    """Why `user` may not do `action` now, or None when allowed."""
    if action not in TRANSITIONS:
        return f"unknown action {action!r}"
    frm, _, who = TRANSITIONS[action]
    if status not in frm:
        return f"not possible while the scenario is {status.replace('_', ' ')}"
    admin = user.get("role") == "admin"
    if who == "system":
        return "only the execution engine does this"
    if who == "editor" and not (admin or scenario.get("owner_id") == user.get("user_id")):
        return "only the owner or an administrator may do this"
    if who == "approver":
        if not admin:
            return "only an administrator may review"
        if version_author is not None and version_author == user.get("user_id"):
            return "the author of a version cannot review it (four eyes)"
    return None


_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,39}$")


def validate(doc: Dict[str, Any], step_types: Dict[str, Any]) -> Dict[str, Any]:
    """A cleaned copy of a scenario document, or ModelError naming the first problem. Unknown keys are dropped."""
    if not isinstance(doc, dict):
        raise ModelError("the scenario must be an object")
    out: Dict[str, Any] = {
        "description": str(doc.get("description") or "")[:4000],
        "category": str(doc.get("category") or "")[:80],
        "tags": [str(t)[:40] for t in (doc.get("tags") or [])][:20],
        "priority": doc.get("priority") or "normal",
        "preconditions": [str(p)[:500] for p in (doc.get("preconditions") or [])][:30],
        "timeout_s": _int(doc.get("timeout_s", 600), 1, 86400, "timeout_s"),
        "retry": _retry(doc.get("retry") or {}, "retry"),
        "parameters": [], "steps": [], "expected": [],
    }
    if out["priority"] not in PRIORITIES:
        raise ModelError(f"priority must be one of {', '.join(PRIORITIES)}", "priority")
    names = set()
    for p in (doc.get("parameters") or [])[:50]:
        n = str((p or {}).get("name") or "")
        if not _ID.match(n) or n in names:
            raise ModelError(f"parameter name {n!r} must be unique: a letter, then letters, digits, _ or -", "parameters")
        names.add(n)
        if p.get("secret") and p.get("default") not in (None, ""):
            raise ModelError(f"parameter {n!r} is secret: it has no default (a scenario is readable by everyone); "
                             "give its value when the run starts", "parameters")
        out["parameters"].append({"name": n, "default": None if p.get("secret") else p.get("default"),
                                  "description": str(p.get("description") or "")[:300], "secret": bool(p.get("secret"))})
    steps = doc.get("steps") or []
    if not isinstance(steps, list) or len(steps) > 200:
        raise ModelError("at most 200 steps", "steps")
    ids = set()
    for i, s in enumerate(steps):
        if not isinstance(s, dict):
            raise ModelError(f"step {i + 1} must be an object", "steps")
        sid = str(s.get("id") or f"s{i + 1}")
        if not _ID.match(sid) or sid in ids:
            raise ModelError(f"step {i + 1}: id {sid!r} must be unique", "steps")
        ids.add(sid)
        t = s.get("type")
        if t not in step_types:
            raise ModelError(f"step {i + 1}: unknown type {t!r} (available: {', '.join(sorted(step_types))})", "steps")
        cfg = s.get("config") or {}
        try:
            cfg = step_types[t].clean(cfg)
        except ValueError as e:
            raise ModelError(f"step {i + 1} ({t}): {e}", "steps")
        alist = _assertions(s.get("assertions") or [], f"step {i + 1}")
        when = s.get("when")
        if when is not None:
            when = _assertions([when], f"step {i + 1} condition")[0]
            src = str(when.get("step") or "")
            if src and src not in ids - {sid}:
                raise ModelError(f"step {i + 1}: the condition refers to {src!r}, which is not an earlier step", "steps")
        out["steps"].append({"id": sid, "name": str(s.get("name") or t)[:120], "type": t, "config": cfg, "assertions": alist,
                             "timeout_s": _int(s.get("timeout_s", step_types[t].default_timeout), 1, 86400, f"step {i + 1} timeout"),
                             "retry": _retry(s["retry"], f"step {i + 1} retry") if s.get("retry") else None,
                             "when": when, "notes": str(s.get("notes") or "")[:2000]})
    out["expected"] = _assertions(doc.get("expected") or [], "expected results")
    return out


def _int(v: Any, lo: int, hi: int, field: str) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ModelError(f"{field} must be a whole number", field)
    if not lo <= n <= hi:
        raise ModelError(f"{field} must be between {lo} and {hi}", field)
    return n


def _retry(r: Dict[str, Any], field: str) -> Dict[str, int]:
    if not isinstance(r, dict):
        raise ModelError(f"{field} must be an object", field)
    return {"max_attempts": _int(r.get("max_attempts", 1), 1, 10, f"{field}.max_attempts"),
            "delay_s": _int(r.get("delay_s", 5), 0, 3600, f"{field}.delay_s")}


def _assertions(lst: List[Any], where: str) -> List[Dict[str, Any]]:
    if not isinstance(lst, list) or len(lst) > 50:
        raise ModelError(f"{where}: at most 50 assertions", "assertions")
    out, seen = [], set()
    for j, a in enumerate(lst):
        if not isinstance(a, dict):
            raise ModelError(f"{where}, assertion {j + 1} must be an object", "assertions")
        aid = str(a.get("id") or f"a{j + 1}")
        if aid in seen:
            raise ModelError(f"{where}: assertion id {aid!r} is used twice", "assertions")
        seen.add(aid)
        clean = {"id": aid, "target": str(a.get("target") or "")[:200], "op": a.get("op"), "expected": a.get("expected"),
                 "required": a.get("required", True) is not False, "label": str(a.get("label") or "")[:200]}
        if a.get("tolerance") is not None:
            clean["tolerance"] = a["tolerance"]
        if a.get("step"):
            clean["step"] = str(a["step"])[:40]
        bad = AS.check_definition(clean)
        if bad:
            raise ModelError(f"{where}, assertion {aid}: {bad}", "assertions")
        out.append(clean)
    return out


def diff(a: Dict[str, Any], b: Dict[str, Any]) -> List[Dict[str, Any]]:
    """What changed from version document `a` to `b`, step by step and field by field (for the version comparison)."""
    out: List[Dict[str, Any]] = []
    for k in ("description", "category", "tags", "priority", "preconditions", "parameters", "timeout_s", "retry", "expected"):
        if a.get(k) != b.get(k):
            out.append({"where": k, "change": "changed", "before": a.get(k), "after": b.get(k)})
    sa = {s["id"]: s for s in a.get("steps") or []}
    sb = {s["id"]: s for s in b.get("steps") or []}
    for sid in sa:
        if sid not in sb:
            out.append({"where": f"step {sid}", "change": "removed", "before": sa[sid]["name"], "after": None})
    for sid, s in sb.items():
        if sid not in sa:
            out.append({"where": f"step {sid}", "change": "added", "before": None, "after": s["name"]})
            continue
        for k in ("name", "type", "config", "assertions", "timeout_s", "retry", "when", "notes"):
            if sa[sid].get(k) != s.get(k):
                out.append({"where": f"step {sid} · {k}", "change": "changed", "before": sa[sid].get(k), "after": s.get(k)})
    order_a = [s["id"] for s in a.get("steps") or [] if s["id"] in sb]
    order_b = [s["id"] for s in b.get("steps") or [] if s["id"] in sa]
    if order_a != order_b:
        out.append({"where": "steps", "change": "reordered", "before": order_a, "after": order_b})
    return out

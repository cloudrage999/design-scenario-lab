"""The assertion engine: expected results checked against actual values.

An assertion is a small JSON object:

    {"id": "a1", "target": "status", "op": "eq", "expected": 200, "required": true}
    {"id": "a2", "target": "body.items[0].price", "op": "between", "expected": [10, 20], "tolerance": 0.5}
    {"id": "a3", "target": "duration_ms", "op": "lt", "expected": 800}

`target` picks the actual value out of a step's output with a path (dots for keys, [n] for list items). `evaluate` never
raises: every outcome is one of the statuses below, with the actual value, the expected value and a reason a person can read.

    passed        the actual value meets the expectation
    failed        it does not
    skipped       not evaluated on purpose (the step was skipped, a dry run, a condition was false)
    inconclusive  the actual value is not available (missing path, step produced nothing): NEVER counted as passed
    error         the assertion itself is wrong (unknown operator, an expected value of the wrong kind, a bad pattern)
    timed_out     the step ran out of time before there was anything to check

A step passes only when every REQUIRED assertion passed. Optional assertions are reported but do not decide the outcome.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple

PASSED, FAILED, SKIPPED, INCONCLUSIVE, ERROR, TIMED_OUT = "passed", "failed", "skipped", "inconclusive", "error", "timed_out"
STATUSES = (PASSED, FAILED, SKIPPED, INCONCLUSIVE, ERROR, TIMED_OUT)

# operator -> (label, what `expected` must be)
OPS: Dict[str, Tuple[str, str]] = {
    "eq": ("equals", "any"), "ne": ("does not equal", "any"),
    "contains": ("contains", "any"), "not_contains": ("does not contain", "any"),
    "gt": ("greater than", "number"), "ge": ("at least", "number"), "lt": ("less than", "number"), "le": ("at most", "number"),
    "between": ("between", "range"), "matches": ("matches the pattern", "pattern"), "not_matches": ("does not match the pattern", "pattern"),
    "exists": ("exists", "none"), "not_exists": ("does not exist", "none"),
    "in": ("is one of", "list"), "length_eq": ("has length", "number"),
}
_MISSING = object()
_PATH = re.compile(r"([^.\[\]]+)|\[(\d+)\]")
MAX_PATTERN = 500


def pick(data: Any, path: str) -> Any:
    """The value at `path` in `data` (a.b[2].c), or _MISSING. An empty path is the whole value."""
    if path in ("", "$", None):
        return data
    cur = data
    for key, idx in _PATH.findall(str(path).lstrip("$.")):
        if idx:
            if not isinstance(cur, list) or int(idx) >= len(cur):
                return _MISSING
            cur = cur[int(idx)]
        else:
            if isinstance(cur, dict) and key in cur:
                cur = cur[key]
            elif isinstance(cur, str) and key != "":
                try:                                     # a JSON text (an HTTP body) can be looked into
                    cur = json.loads(cur)
                    cur = cur[key] if isinstance(cur, dict) and key in cur else _MISSING
                except ValueError:
                    return _MISSING
                if cur is _MISSING:
                    return _MISSING
            else:
                return _MISSING
    return cur


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    if isinstance(v, str):
        try:
            f = float(v.strip())
            return f if math.isfinite(f) else None
        except ValueError:
            return None
    return None


def _short(v: Any, n: int = 300) -> Any:
    if v is _MISSING:
        return None
    if isinstance(v, (dict, list)):
        s = json.dumps(v, ensure_ascii=False, default=str)
        return v if len(s) <= n else s[:n] + "…"
    if isinstance(v, str) and len(v) > n:
        return v[:n] + "…"
    return v


def result(a: Dict[str, Any], status: str, actual: Any, reason: str) -> Dict[str, Any]:
    return {"id": a.get("id"), "target": a.get("target", ""), "op": a.get("op"), "expected": a.get("expected"),
            "actual": _short(actual), "required": a.get("required", True) is not False, "status": status, "reason": reason}


def check_definition(a: Dict[str, Any]) -> Optional[str]:
    """Why this assertion cannot be evaluated, or None. Used when a scenario is saved and again when it runs."""
    op = a.get("op")
    if op not in OPS:
        return f"unknown operator {op!r}"
    kind, exp = OPS[op][1], a.get("expected")
    if kind == "number" and _num(exp) is None:
        return f"'{OPS[op][0]}' needs a number as the expected value"
    if kind == "range":
        if not (isinstance(exp, list) and len(exp) == 2 and _num(exp[0]) is not None and _num(exp[1]) is not None):
            return "'between' needs [low, high]"
        if _num(exp[0]) > _num(exp[1]):
            return "'between' needs low <= high"
    if kind == "list" and not isinstance(exp, list):
        return "'is one of' needs a list"
    if kind == "pattern":
        if not isinstance(exp, str) or len(exp) > MAX_PATTERN:
            return f"the pattern must be text of at most {MAX_PATTERN} characters"
        try:
            re.compile(exp)
        except re.error as e:
            return f"the pattern is not valid: {e}"
    tol = a.get("tolerance")
    if tol is not None and (_num(tol) is None or _num(tol) < 0):
        return "the tolerance must be a number of at least 0"
    return None


def _eq(actual: Any, expected: Any, tol: float) -> bool:
    na, ne = _num(actual), _num(expected)
    if na is not None and ne is not None and not isinstance(actual, bool) and not isinstance(expected, bool):
        return abs(na - ne) <= tol
    return actual == expected


def evaluate(a: Dict[str, Any], output: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """One assertion against one step output. Never raises."""
    bad = check_definition(a)
    if bad:
        return result(a, ERROR, None, bad)
    if output is None:
        return result(a, INCONCLUSIVE, None, "the step produced no output to check")
    op, exp = a["op"], a.get("expected")
    actual = pick(output, a.get("target", ""))
    if op == "exists":
        return result(a, PASSED if actual is not _MISSING else FAILED, actual, "present" if actual is not _MISSING else "not present")
    if op == "not_exists":
        return result(a, PASSED if actual is _MISSING else FAILED, actual, "not present" if actual is _MISSING else "present")
    if actual is _MISSING:
        return result(a, INCONCLUSIVE, None, f"no value at {a.get('target') or 'the output'}: cannot tell")
    tol = _num(a.get("tolerance")) or 0.0
    label = OPS[op][0]
    try:
        if op in ("eq", "ne"):
            ok = _eq(actual, exp, tol)
            ok = ok if op == "eq" else not ok
        elif op in ("contains", "not_contains"):
            if isinstance(actual, str):
                ok = str(exp) in actual
            elif isinstance(actual, (list, dict)):
                ok = exp in actual
            else:
                return result(a, ERROR, actual, f"'{label}' needs text, a list or an object, got {type(actual).__name__}")
            ok = ok if op == "contains" else not ok
        elif op in ("gt", "ge", "lt", "le"):
            na = _num(actual)
            if na is None:
                return result(a, FAILED, actual, f"expected a number, got {type(actual).__name__}")
            ne = _num(exp)
            ok = {"gt": na > ne - tol, "ge": na >= ne - tol, "lt": na < ne + tol, "le": na <= ne + tol}[op]
            if op in ("gt", "lt") and tol == 0:
                ok = na > ne if op == "gt" else na < ne
        elif op == "between":
            na = _num(actual)
            if na is None:
                return result(a, FAILED, actual, f"expected a number, got {type(actual).__name__}")
            lo, hi = _num(exp[0]), _num(exp[1])
            ok = lo - tol <= na <= hi + tol
        elif op in ("matches", "not_matches"):
            ok = re.search(exp, actual if isinstance(actual, str) else json.dumps(actual, default=str)) is not None
            ok = ok if op == "matches" else not ok
        elif op == "in":
            ok = any(_eq(actual, e, tol) for e in exp)
        elif op == "length_eq":
            if not hasattr(actual, "__len__"):
                return result(a, FAILED, actual, f"a {type(actual).__name__} has no length")
            ok = len(actual) == int(_num(exp))
        else:                                            # pragma: no cover - check_definition caught it
            return result(a, ERROR, actual, f"unknown operator {op!r}")
    except Exception as e:  # noqa: BLE001 - an assertion never breaks a run
        return result(a, ERROR, actual, f"could not evaluate: {type(e).__name__}: {e}")
    tol_txt = f" (tolerance {tol:g})" if tol else ""
    want = f"{label} {json.dumps(exp, default=str)}{tol_txt}"
    return result(a, PASSED if ok else FAILED, actual, want if ok else f"expected: {want}")


def evaluate_all(assertions: List[Dict[str, Any]], output: Optional[Dict[str, Any]], step_status: str = PASSED) -> List[Dict[str, Any]]:
    """Every assertion of a step. When the step itself was skipped or timed out there is nothing to check: the assertions get
    that status rather than a pass."""
    if step_status in (SKIPPED, TIMED_OUT, ERROR):
        why = {SKIPPED: "the step was skipped", TIMED_OUT: "the step timed out before it produced a result",
               ERROR: "the step failed before it produced a result"}[step_status]
        return [result(a, step_status if step_status != ERROR else INCONCLUSIVE, None, why) for a in assertions]
    return [evaluate(a, output) for a in assertions]


def outcome(results: List[Dict[str, Any]]) -> str:
    """The step's verdict from its assertion results: failed if a required one failed, then error, timed_out, inconclusive;
    passed only when every required assertion passed (and there was at least one, or none was asked for)."""
    req = [r for r in results if r["required"]]
    for st in (FAILED, ERROR, TIMED_OUT, INCONCLUSIVE):
        if any(r["status"] == st for r in req):
            return st
    if req and all(r["status"] == SKIPPED for r in req):
        return SKIPPED
    return PASSED

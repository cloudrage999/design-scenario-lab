"""The assertion engine (scenarios/assertions.py): every operator, tolerance, paths, and above all that nothing is ever
reported as passed when the actual value is missing or the check could not be made."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from scenarios import assertions as A  # noqa: E402

OUT = {"status": 200, "duration_ms": 412.5, "body": {"items": [{"price": 19.99, "name": "Lamp"}, {"price": 5}], "total": 2,
                                                   "message": "order accepted"}, "text": '{"ok": true, "n": 3}'}


def ev(**a):
    a.setdefault("id", "a1")
    return A.evaluate(a, OUT)


@pytest.mark.parametrize("a,status", [
    (dict(target="status", op="eq", expected=200), A.PASSED),
    (dict(target="status", op="eq", expected=201), A.FAILED),
    (dict(target="status", op="ne", expected=500), A.PASSED),
    (dict(target="body.message", op="contains", expected="accepted"), A.PASSED),
    (dict(target="body.message", op="not_contains", expected="rejected"), A.PASSED),
    (dict(target="body.items", op="length_eq", expected=2), A.PASSED),
    (dict(target="body.items[0].price", op="gt", expected=19.98), A.PASSED),
    (dict(target="body.items[0].price", op="lt", expected=10), A.FAILED),
    (dict(target="body.items[0].price", op="between", expected=[10, 20]), A.PASSED),
    (dict(target="duration_ms", op="le", expected=412.5), A.PASSED),
    (dict(target="body.items[1].name", op="exists"), A.FAILED),
    (dict(target="body.items[1].name", op="not_exists"), A.PASSED),
    (dict(target="body.message", op="matches", expected=r"^order \w+$"), A.PASSED),
    (dict(target="status", op="in", expected=[200, 204]), A.PASSED),
    (dict(target="text.n", op="eq", expected=3), A.PASSED),                     # a JSON text is looked into
])
def test_operators(a, status):
    r = ev(**a)
    assert r["status"] == status, r
    assert r["reason"]


def test_tolerance_for_numbers():
    assert ev(target="body.items[0].price", op="eq", expected=20, tolerance=0.02)["status"] == A.PASSED
    assert ev(target="body.items[0].price", op="eq", expected=20, tolerance=0.001)["status"] == A.FAILED
    assert ev(target="body.items[0].price", op="between", expected=[20, 30], tolerance=0.05)["status"] == A.PASSED
    assert ev(target="status", op="eq", expected="200")["status"] == A.PASSED, "a number written as text compares as a number"


def test_missing_values_are_never_passed():
    r = ev(target="body.nothing.here", op="eq", expected=None)
    assert r["status"] == A.INCONCLUSIVE and "cannot tell" in r["reason"]
    r = ev(target="body.items[9].price", op="lt", expected=100)
    assert r["status"] == A.INCONCLUSIVE
    assert A.evaluate({"id": "a", "target": "status", "op": "eq", "expected": 200}, None)["status"] == A.INCONCLUSIVE


def test_wrong_definitions_are_errors_not_failures():
    assert ev(target="status", op="bigger", expected=1)["status"] == A.ERROR
    assert ev(target="status", op="gt", expected="many")["status"] == A.ERROR
    assert ev(target="status", op="between", expected=[5, 1])["status"] == A.ERROR
    assert ev(target="body.message", op="matches", expected="(unclosed")["status"] == A.ERROR
    assert ev(target="status", op="eq", expected=1, tolerance=-1)["status"] == A.ERROR
    assert ev(target="status", op="contains", expected="2")["status"] == A.ERROR, "contains on a number makes no sense"
    assert A.check_definition({"op": "matches", "expected": "x" * 600}) is not None


def test_wrong_kind_of_actual_value_is_a_failure():
    r = ev(target="body.message", op="gt", expected=1)
    assert r["status"] == A.FAILED and "number" in r["reason"]


def test_step_status_decides_when_there_was_nothing_to_check():
    lst = [{"id": "a", "target": "status", "op": "eq", "expected": 200}]
    assert A.evaluate_all(lst, None, A.SKIPPED)[0]["status"] == A.SKIPPED
    assert A.evaluate_all(lst, None, A.TIMED_OUT)[0]["status"] == A.TIMED_OUT
    assert A.evaluate_all(lst, None, A.ERROR)[0]["status"] == A.INCONCLUSIVE


def test_outcome_needs_every_required_assertion():
    def r(st, req=True):
        return {"status": st, "required": req}
    assert A.outcome([r(A.PASSED), r(A.FAILED, req=False)]) == A.PASSED, "an optional failure is reported, not decisive"
    assert A.outcome([r(A.PASSED), r(A.FAILED)]) == A.FAILED
    assert A.outcome([r(A.PASSED), r(A.INCONCLUSIVE)]) == A.INCONCLUSIVE
    assert A.outcome([r(A.ERROR), r(A.INCONCLUSIVE)]) == A.ERROR
    assert A.outcome([r(A.SKIPPED), r(A.SKIPPED)]) == A.SKIPPED
    assert A.outcome([]) == A.PASSED


def test_long_actual_values_are_shortened_in_results():
    r = A.evaluate({"id": "a", "target": "", "op": "exists"}, {"x": "y" * 5000})
    assert r["status"] == A.PASSED and len(str(r["actual"])) < 400

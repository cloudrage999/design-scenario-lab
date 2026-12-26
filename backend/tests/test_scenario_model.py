"""The scenario model (scenarios/model.py): document validation, lifecycle transitions and who may make them, version diff."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from scenarios import model as M, steps as ST  # noqa: E402

OWNER = {"user_id": 5, "role": "user"}
OTHER = {"user_id": 6, "role": "user"}
ADMIN = {"user_id": 1, "role": "admin"}
SC = {"owner_id": 5}


def doc(**kw):
    d = {"steps": [{"id": "s1", "type": "health", "config": {"url": "https://status.example.com/health"}},
                   {"id": "s2", "type": "manual", "config": {"instructions": "Open the app and sign in"},
                    "assertions": [{"target": "decision", "op": "eq", "expected": "passed"}]}],
         "parameters": [{"name": "base_url", "default": "https://a.example.com"}]}
    d.update(kw)
    return d


def test_a_good_document_is_cleaned():
    out = M.validate(doc(extra_key="dropped"), ST.TYPES)
    assert "extra_key" not in out and out["priority"] == "normal" and out["timeout_s"] == 600
    assert out["steps"][0]["timeout_s"] == ST.TYPES["health"].default_timeout
    assert out["steps"][1]["assertions"][0]["id"] == "a1" and out["steps"][1]["assertions"][0]["required"] is True


@pytest.mark.parametrize("bad,where", [
    (dict(steps=[{"type": "shell", "config": {"cmd": "rm -rf /"}}]), "unknown type"),
    (dict(steps=[{"id": "s1", "type": "wait", "config": {"seconds": 5}}, {"id": "s1", "type": "wait", "config": {}}]), "unique"),
    (dict(steps=[{"type": "manual", "config": {}}]), "instructions are required"),
    (dict(steps=[{"type": "http", "config": {"url": "ftp://x"}}]), "http and https"),
    (dict(steps=[{"type": "wait", "config": {"seconds": 99999}}]), "between 0 and 3600"),
    (dict(steps=[{"type": "check", "config": {}, "assertions": [{"op": "gt", "expected": "a lot"}]}]), "needs a number"),
    (dict(steps=[{"id": "s1", "type": "check", "config": {}, "when": {"step": "s9", "target": "steps.s9.outcome", "op": "eq", "expected": "passed"}}]), "earlier step"),
    (dict(priority="urgent"), "priority"),
    (dict(timeout_s=0), "timeout_s"),
    (dict(parameters=[{"name": "1bad"}]), "parameter name"),
])
def test_bad_documents_are_refused_with_a_reason(bad, where):
    with pytest.raises(M.ModelError) as e:
        M.validate(doc(**bad), ST.TYPES)
    assert where in e.value.message


def test_http_addresses_may_be_built_from_a_parameter():
    out = M.validate(doc(steps=[{"type": "http", "config": {"url": "${base_url}/orders"}}]), ST.TYPES)
    assert out["steps"][0]["config"]["url"] == "${base_url}/orders"


def test_lifecycle_transitions_and_who_may_make_them():
    assert M.can("submit", M.DRAFT, OWNER, SC) is None
    assert "owner or an administrator" in M.can("submit", M.DRAFT, OTHER, SC)
    assert "not possible" in M.can("submit", M.APPROVED, OWNER, SC)
    assert "administrator" in M.can("approve", M.IN_REVIEW, OWNER, SC)
    assert M.can("approve", M.IN_REVIEW, ADMIN, SC, version_author=5) is None
    assert "four eyes" in M.can("approve", M.IN_REVIEW, ADMIN, SC, version_author=1)
    assert M.can("mark_ready", M.APPROVED, OWNER, SC) is None
    assert "engine" in M.can("start", M.READY, ADMIN, SC), "nobody starts a run by changing the status"
    assert M.can("archive", M.RUNNING, ADMIN, SC) is not None, "a running scenario is not archived under the run"
    assert M.can("restore", M.ARCHIVED, OWNER, SC) is None
    assert "unknown" in M.can("delete", M.DRAFT, ADMIN, SC)


def test_every_status_can_be_left_except_through_rules():
    reach = {M.DRAFT}
    changed = True
    while changed:
        changed = False
        for frm, to, _ in M.TRANSITIONS.values():
            if reach & set(frm) and to not in reach:
                reach.add(to); changed = True
    assert reach == set(M.STATUSES), "every status is reachable from draft"


def test_version_diff_names_what_changed():
    a = M.validate(doc(), ST.TYPES)
    b = M.validate(doc(timeout_s=900, steps=[doc()["steps"][1], {"id": "s3", "type": "wait", "config": {"seconds": 2}},
                                             dict(doc()["steps"][0], config={"url": "https://status.example.com/v2"})]), ST.TYPES)
    ch = {(c["where"], c["change"]) for c in M.diff(a, b)}
    assert ("timeout_s", "changed") in ch and ("step s3", "added") in ch and ("step s1 · config", "changed") in ch
    assert ("steps", "reordered") in ch

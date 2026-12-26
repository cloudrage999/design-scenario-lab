# Scenario Lab: the product

Scenario Lab is for designing, reviewing, running and reporting test scenarios: a list of steps, each with the results you expect, checked by an assertion engine that never reports a pass it cannot prove. Runs are durable (they survive a restart), can wait for a person, and leave a report built from what actually happened.

It is built on the App Base platform. Everything in the other pages of `docs/` (sign-in, Team Workspace, monitoring, configuration, backups, install) applies unchanged; this page describes what Scenario Lab adds.

## A scenario

A scenario has a name, an owner, a status and versions. A version is a document that never changes once it is submitted for review:

| Part | What |
|---|---|
| Details | description, category, tags, priority, preconditions (shown before a run) |
| Parameters | named values used as `${name}` in any step setting; a **secret** parameter has no default, is asked when a real run starts, stored encrypted with the platform key and never shown, stored or exported in clear |
| Steps | run from top to bottom; each has a type, its settings, a time limit, a retry policy, an optional condition ("run only if…") and its expected results |
| Expected results of the run | checked after the last step over the totals (`failed`, `skipped`, `inconclusive`, `error`, `timed_out`, `passed`, `steps`) |
| Run time limit | the whole run ends as timed out past it |

### Step types

Only types that can run safely are offered; nothing runs code or shell commands written by a user.

| Type | What it does | What can be checked |
|---|---|---|
| HTTP request | one request (GET, POST, PUT, PATCH, DELETE, HEAD) to a host on the administrators' allow-list; redirects are reported, never followed; the response is kept up to 1 MB | `status`, `headers.<name>`, `body.<path>` (JSON is looked into), `duration_ms`, `redirect` |
| Service health check | GET an address on the allow-list; passes when it answers 2xx (or by its own checks) | `status`, `ok`, `duration_ms` |
| Manual verification | a person does something and records passed / failed, a note, and the values they were asked to write down | `decision`, `observed.<name>`, `note` |
| Approval checkpoint | an administrator confirms before the run goes on | `decision` |
| Wait | a pause of up to an hour | — |
| Check values | no action: checks over the parameters and earlier steps | `params.<name>`, `steps.<id>.<value>`, `steps.<id>.outcome` |

A product can register more types (`scenarios.steps.register`); they must be equally safe.

### Assertions

Operators: equals, does not equal, contains, does not contain, greater than, at least, less than, at most, between (with a tolerance for numbers), matches / does not match a pattern, is one of, has length, exists, does not exist. Each assertion is required or optional. Every result says the expected value, the actual value and why.

| Result | Meaning |
|---|---|
| passed | the actual value meets the expectation |
| failed | it does not |
| skipped | not evaluated on purpose (a false condition, a dry run, an earlier failure) |
| inconclusive | the actual value is not there (a missing field, a step that produced nothing): **never counted as passed** |
| error | the assertion itself is wrong (unknown operator, a bad pattern, an expected value of the wrong kind) |
| timed_out | the step ran out of time before there was anything to check |

A step passes only when every required assertion passed. A run passes only when every step passed (or was skipped on purpose) and the run's own expected results passed.

## Lifecycle

```
draft ──submit──▶ in review ──approve──▶ approved ──make ready──▶ ready ──run──▶ running ──▶ passed | failed | cancelled
  ▲                  │                                              ▲                              │
  └─request changes──┘                                              └──────── make ready ──────────┘
any state but running ──archive──▶ archived ──restore──▶ draft
```

| Action | Who |
|---|---|
| create a scenario | every signed-in person (they become its owner) |
| edit, submit, make ready, archive, restore | the owner or an administrator |
| approve, request changes | an administrator who did not write that version (four eyes) |
| run, dry run, cancel | the owner or an administrator |
| decide a manual step | the person who started the run, the owner or an administrator; an approval checkpoint: an administrator |
| view scenarios, runs and reports | every signed-in person |
| settings (allowed hosts, limits) | administrators |

Editing a scenario past draft starts a new draft version; the approved version stays what real runs use until the new one is approved. Edits use optimistic locking: a change made from a stale page is refused. Every change and every action is in the scenario's history and the audit log.

## Runs

- **Real run**: the approved version, on an approved scenario made ready. One real run of a scenario at a time.
- **Dry run**: the current version, at any time except archived: every step is validated and walked through, nothing is called, nobody is asked, the scenario's status does not change.
- **Durable**: runs live in PostgreSQL. Any backend slot claims queued runs (one at a time per run, `FOR UPDATE SKIP LOCKED`), at most `max_concurrent_runs` at once. The holder writes a heartbeat; when a slot dies, its runs are resumed by another from the first step that had not finished. Finished steps are never repeated; the step that was in progress when the slot died runs again.
- **Waiting**: a manual or approval step parks the run and frees the worker until a person decides.
- **Retries and timeouts** per step; a deadline for the whole run; cancel at any time.
- **Idempotency**: a run started twice with the same `idempotency_key` is one run.
- **Compare**: two runs step by step (result and actual values), and two versions field by field.
- **Reports**: HTML for people, JSON for tools, CSV for spreadsheets, built from the stored run and naming the version and the SHA-256 of the exact document that ran.

## Settings (administrators)

| Setting | Default | |
|---|---|---|
| Hosts scenarios may call | none | `host`, `host:port` or `*.domain`; no paths, no plain `*` |
| Runs at the same time | 4 | across all backend slots |
| Check TLS certificates | on | |
| Keep finished runs for | 180 days | then they are deleted with their steps |

## Product code

| Path | What |
|---|---|
| `backend/app/scenarios/` | model and lifecycle, assertions, step types, executor, API, reports, schema |
| `backend/scripts/migrations/0500_scenario_lab.sql` | the tables (also created idempotently at start-up) |
| `frontend-src/src/features/scenarios/` | the Scenario Lab tab: library, designer, runs, settings |
| `backend/tests/test_scenario_*.py`, `testkit/e2e/scenario_*.py` | tests |

## Not done yet

- Step types for database queries, command execution through approved integrations, file or artifact checks, metric queries, log patterns and plugins with their own sandbox. HTTP to an allow-listed host covers metrics and log APIs that speak HTTP.
- Conditional branching beyond "run this step only if"; dependencies between scenarios; scheduled runs.
- Attaching files as evidence inside a run (files can be shared in the Team Workspace).
- Scenario-level permissions per team; today the owner, administrators and everyone (read) apply.

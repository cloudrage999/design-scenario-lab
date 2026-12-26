# Scenario Lab

Design, review, run and report test scenarios. A scenario is a list of steps, each with the results you expect; an administrator reviews it before it runs for real; runs survive restarts, can wait for a person, and end with a report that shows, for every check, what was expected, what actually came back and why it passed or not. Nothing is reported as passed when the actual value was missing.

Built on [App Base](docs/ARCHITECTURE.md) (FastAPI, React and TypeScript, PostgreSQL, Redis, nginx; one Docker Compose stack, installed offline).

![A finished run: every check with its expected and actual value](docs/images/scn_run.png)

## What it does

| | |
|---|---|
| Scenarios | details, parameters (secret ones encrypted and never shown), preconditions, steps, expected results; versions that never change once submitted; duplicate; compare versions |
| Steps | HTTP request and service health check (only to hosts administrators allow, no redirects followed), manual verification, approval checkpoint, wait, check values across steps; time limits, retries, "run only if" conditions |
| Assertions | equals, contains, greater / less than, between with tolerance, patterns, is one of, length, exists; required or optional; results passed, failed, skipped, inconclusive, error, timed out |
| Lifecycle | draft → in review → approved → ready → running → passed / failed / cancelled; archived; four-eyes approval; every change in the history and the audit log |
| Runs | real runs and dry runs, durable in PostgreSQL, claimed by any backend slot, resumed when a slot dies, waiting for a person on manual steps, cancel, deadline, concurrency limit, idempotency keys |
| Results | step by step with expected and actual values, run comparison, HTML / JSON / CSV reports naming the exact version that ran |

<table>
<tr>
<td><img src="docs/images/scn_design.png" alt="The designer: steps with their settings and checks"></td>
<td><img src="docs/images/scn_waiting.png" alt="A run waiting for a person"></td>
</tr>
<tr>
<td><img src="docs/images/scn_library.png" alt="The library of scenarios"></td>
<td><img src="docs/images/home.png" alt="Home"></td>
</tr>
</table>

And everything the platform brings: sign-in with optional two-step verification, roles and audit log, Team Workspace, monitoring, configuration, backups, offline install and update.

## Not included yet

Database-query, command, file and log step types; branching beyond "run only if"; dependencies between scenarios; scheduled runs; evidence files attached inside a run; per-team permissions. Details in [docs/PRODUCT.md](docs/PRODUCT.md).

## Quick start

Development: `scripts/linux/dev-setup.sh` (or the macOS / Windows script), then https://localhost. Without Docker: `bash testkit/stack.sh up`, then `python3 testkit/e2e/scenario_check.py` for a scenario that runs against the backend itself. See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

Before an HTTP or health step can run, an administrator adds the hosts it may call in Scenario Lab › Settings.

Server: build one package with `./make-release.sh`, carry it to the server, run `sudo ./install.sh --dir /opt/scenariolab --host <name>`. See [docs/INSTALL.md](docs/INSTALL.md).

## Documentation

| | |
|---|---|
| [The product](docs/PRODUCT.md) | scenarios, step types, assertions, lifecycle and permissions, runs, settings, what is not done |
| [User guide](docs/USER-GUIDE.md) | the platform tabs |
| [Installation](docs/INSTALL.md) · [Configuration](docs/CONFIGURATION.md) · [Backup and recovery](docs/BACKUP-RECOVERY.md) | operations |
| [Architecture](docs/ARCHITECTURE.md) · [API](docs/API.md) · [Development](docs/DEVELOPMENT.md) · [Testing](docs/TESTING.md) | for contributors |
| [Security model](docs/SECURITY-MODEL.md) · [Threat model](docs/THREAT-MODEL.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) | |
| [Contributing](CONTRIBUTING.md) · [Security policy](SECURITY.md) · [Changelog](CHANGELOG.md) | |

## Status

Tested here: the assertion engine and the model by unit tests, the executor end to end on a real PostgreSQL with a local HTTP service (lifecycle, manual steps, retries, timeouts, deadline, cancel, recovery after a dead worker, dry runs, idempotency, allow-list, secret handling, comparisons, reports), the API with the real background executor and the browser workflow against the running stack, the platform's suites. Not yet verified: a full install on a real Docker host.

# shellcheck shell=bash
# Scenario Lab's own suites (sourced by run_all.sh): the API and the real executor loop against the backend's own /health,
# then the browser (library, designer, a run waiting for a person, deciding it by clicking).
suite scenario-api     "$PY" testkit/e2e/scenario_check.py
suite scenario-ui      python3 testkit/e2e/scenario_ui.py

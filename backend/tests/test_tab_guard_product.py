"""Scenario Lab's own tab is guarded like the platform's: its API belongs to the 'scenarios' tab."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
import tab_access  # noqa: E402


def test_the_product_tab_owns_its_api():
    assert "scenarios" in tab_access.TABS
    for p in ("/api/scenarios", "/api/scenarios/12/runs", "/api/scenarios/runs/3/report"):
        assert tab_access.tab_of("GET", p) == "scenarios", p
    assert tab_access.tab_of("GET", "/api/scenariosx") is None

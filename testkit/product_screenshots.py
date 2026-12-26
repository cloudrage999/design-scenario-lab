"""Screenshots of the Scenario Lab tab for the README, from the running test stack (run testkit/e2e/scenario_check.py first:
it leaves "Kit health check" with a passed run and a run waiting for a person).

    python3 testkit/product_screenshots.py [output folder, default docs/images]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from screenshots import shrink  # noqa: E402
from ui import Session  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), '..', 'docs', 'images')
os.makedirs(OUT, exist_ok=True)

with Session() as s:
    pg = s.login()
    pg.click('#tab-scenarios'); pg.mouse.move(1200, 600); pg.wait_for_timeout(2500)
    pg.screenshot(path=f'{OUT}/scn_library.png'); print('   scn_library')
    pg.locator('button:has-text("Kit health check")').first.click(); pg.wait_for_timeout(2000)
    pg.locator('button:has-text("Health says healthy")').first.click(); pg.wait_for_timeout(800)
    pg.screenshot(path=f'{OUT}/scn_design.png'); print('   scn_design')
    pg.get_by_role('tab', name='Runs', exact=True).first.click(); pg.wait_for_timeout(2500)
    pg.screenshot(path=f'{OUT}/scn_waiting.png'); print('   scn_waiting')
    rows = pg.locator('main ul li button')
    for i in range(rows.count()):
        if 'passed' in rows.nth(i).inner_text().lower().split('\n')[0]:
            rows.nth(i).click(); break
    pg.wait_for_timeout(2500)
    pg.screenshot(path=f'{OUT}/scn_run.png'); print('   scn_run')
shrink()

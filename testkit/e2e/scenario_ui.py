"""Scenario Lab in the browser (run scenario_check.py first: it leaves "Kit health check" with a run waiting for a person):
the library, the designer with its steps, the run with its assertions, deciding the manual step by clicking, the result."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from ui import Session  # noqa: E402

fails = []


def ok(cond, msg):
    print(('PASS ' if cond else 'FAIL ') + msg)
    if not cond:
        fails.append(msg)


with Session() as s:
    pg = s.login()
    pg.click('#tab-scenarios'); pg.mouse.move(1200, 600); pg.wait_for_timeout(2500)
    card = pg.locator('button:has-text("Kit health check")').first
    ok(card.count() == 1, 'the library lists the scenario')
    card.click(); pg.wait_for_timeout(2500)
    body = pg.inner_text('main')
    ok('Steps (4)' in body and 'Backend answers' in body and 'A person looks at Monitoring' in body, 'the designer shows the four steps')
    ok('real runs use approved version' in body, 'the approved version is named')
    pg.locator('button:has-text("Backend answers")').first.click(); pg.wait_for_timeout(500)
    ok(pg.locator('input[placeholder="${base_url}/health"]').count() >= 1 or 'Address' in pg.inner_text('main'), 'a step opens with its settings')
    pg.get_by_role('tab', name='Runs', exact=True).first.click(); pg.wait_for_timeout(2500)
    ok(pg.locator('text=Open Monitoring: is PostgreSQL shown as connected?').count() == 1, 'the waiting run asks the question')
    pg.locator('label:has-text("database") input').first.fill('connected')
    pg.locator('textarea').last.fill('checked in the browser')
    pg.get_by_role('button', name='Passed', exact=True).first.click()
    pg.wait_for_timeout(6000)
    body = pg.inner_text('main')
    ok('decided by admin' in body, 'the decision is shown with who made it')
    ok(pg.locator('main span:has-text("passed")').count() >= 4, 'the steps show passed')
    ok('body.status' in body and 'healthy' in body, 'expected and actual values are shown')
    errs = [e for e in s.errors if 'favicon' not in e]
    ok(not errs, f'no console errors {errs[:3]}')
    bad = [f for f in s.failed if '/api/' in f and not f.startswith('401')]
    ok(not bad, f'no failed requests {bad[:3]}')
print('FAILED' if fails else 'ALL PASSED')
sys.exit(1 if fails else 0)

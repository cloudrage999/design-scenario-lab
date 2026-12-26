"""Scenario Lab against the running backend and its real executor loop: a person writes a scenario, an administrator approves
it (four eyes), it runs for real against the backend's own /health, a manual step waits for the person, the run passes,
reports come out. Leaves the scenario "Kit health check" behind for scenario_ui.py."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import lib  # noqa: E402

fails = []


def ok(cond, msg):
    print(('PASS ' if cond else 'FAIL ') + msg)
    if not cond:
        fails.append(msg)


admin = lib.Api(); admin.login()
dana = lib.Api()
r = dana.call('POST', '/api/auth/login', {'username': 'dana', 'password': os.getenv('KIT_DANA_PW', 'Dana#Pass2026')}); dana.tok = r.get('access_token')
ok(bool(dana.tok), 'dana signed in')
host = lib.BASE.split('://', 1)[1]
st = admin.call('PUT', '/api/scenarios/settings/current', {'allowed_hosts': [host], 'max_concurrent_runs': 4})
ok(host in st.get('allowed_hosts', []), f'allowed host {host}')
ok(dana.call('PUT', '/api/scenarios/settings/current', {'allowed_hosts': []}).get('_error') == 403, 'settings are for administrators')

for s in admin.call('GET', '/api/scenarios?q=Kit%20health%20check')['scenarios']:
    if s['status'] not in ('running', 'archived'):
        admin.call('POST', f"/api/scenarios/{s['id']}/actions/archive", {'comment': 'replaced by a new kit run'})
doc = {'category': 'kit', 'tags': ['health'], 'priority': 'high', 'timeout_s': 120,
       'parameters': [{'name': 'base', 'default': lib.BASE}],
       'preconditions': ['The backend is running'],
       'steps': [{'id': 'up', 'name': 'Backend answers', 'type': 'health', 'config': {'url': '${base}/health'}},
                 {'id': 'body', 'name': 'Health says healthy', 'type': 'http', 'config': {'url': '${base}/health'},
                  'assertions': [{'id': 'code', 'target': 'status', 'op': 'eq', 'expected': 200},
                                 {'id': 'db', 'target': 'body.status', 'op': 'eq', 'expected': 'healthy'},
                                 {'id': 'quick', 'target': 'duration_ms', 'op': 'lt', 'expected': 3000}]},
                 {'id': 'both', 'name': 'Both answered', 'type': 'check', 'config': {},
                  'assertions': [{'id': 'same', 'target': 'steps.up.outcome', 'op': 'eq', 'expected': 'passed'}]},
                 {'id': 'eye', 'name': 'A person looks at Monitoring', 'type': 'manual',
                  'config': {'instructions': 'Open Monitoring: is PostgreSQL shown as connected?', 'observe': ['database']},
                  'assertions': [{'id': 'seen', 'target': 'observed.database', 'op': 'eq', 'expected': 'connected'}]}],
       'expected': [{'id': 'nofail', 'target': 'failed', 'op': 'eq', 'expected': 0}]}
d = dana.call('POST', '/api/scenarios', {'name': 'Kit health check', 'doc': doc})
sid = d['scenario']['id']
ok(d['scenario']['status'] == 'draft' and d['scenario']['owner_name'] == 'dana', 'dana owns a draft')
ok(dana.call('POST', f'/api/scenarios/{sid}/runs', {'mode': 'execute'}).get('_error') == 409, 'a draft cannot run for real')
dana.call('POST', f'/api/scenarios/{sid}/actions/submit', {'comment': 'please review'})
ok(dana.call('POST', f'/api/scenarios/{sid}/actions/approve', {}).get('_error') == 403, 'dana cannot approve her own scenario')
ok(admin.call('POST', f'/api/scenarios/{sid}/actions/approve', {'comment': 'fine'})['scenario']['status'] == 'approved', 'the administrator approves')
ok(dana.call('POST', f'/api/scenarios/{sid}/actions/mark_ready', {})['scenario']['status'] == 'ready', 'ready')


def wait(rid, states, limit=60):
    t0 = time.time()
    while time.time() - t0 < limit:
        r = dana.call('GET', f'/api/scenarios/runs/{rid}')
        if r['run']['status'] in states:
            return r
        time.sleep(0.5)
    return r


run = dana.call('POST', f'/api/scenarios/{sid}/runs', {'mode': 'execute'})
rid = run['run']['id']
r = wait(rid, ('waiting', 'passed', 'failed', 'error'))
ok(r['run']['status'] == 'waiting', f"the background executor ran the automatic steps and waits for dana ({r['run']['status']})")
ok([s['status'] for s in r['steps']] == ['passed', 'passed', 'passed', 'waiting'], f"steps {[s['status'] for s in r['steps']]}")
ok({a['id']: a['status'] for a in r['steps'][1]['assertions']} == {'code': 'passed', 'db': 'passed', 'quick': 'passed'}, 'assertions on the real answer')
dec = dana.call('POST', f'/api/scenarios/runs/{rid}/steps/3/decide', {'passed': True, 'note': 'shown as connected', 'observed': {'database': 'connected'}})
ok(dec.get('status') == 'passed', 'dana decides')
r = wait(rid, ('passed', 'failed', 'error'))
ok(r['run']['status'] == 'passed', f"the run passes ({r['run']['status']})")
ok(dana.call('GET', f'/api/scenarios/{sid}')['scenario']['status'] == 'passed', 'the scenario shows the result')
rep = admin.call('GET', f'/api/scenarios/runs/{rid}/report?fmt=html', raw=True).decode()
ok('Kit health check' in rep and 'SHA-256' in rep, 'HTML report')
csv = admin.call('GET', f'/api/scenarios/runs/{rid}/report?fmt=csv', raw=True).decode('utf-8-sig')
ok('body.status' in csv, 'CSV report')

run2 = dana.call('POST', f'/api/scenarios/{sid}/runs', {'mode': 'execute'})
r = wait(run2['run']['id'], ('waiting',))
ok(r['run']['status'] == 'waiting', 'a second run waits for a person (left for the browser check)')
print('FAILED' if fails else 'ALL SCENARIO CHECKS PASSED')
sys.exit(1 if fails else 0)

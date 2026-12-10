"""Observe normal browsing traffic through a loopback ZAP passive proxy and check security controls."""
import ast
import json
from pathlib import Path
import secrets
import subprocess
import sys
import time

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime import API, BACK, ROOT, RUN, TOOLS

PROXY = 'http://127.0.0.1:18089'
results = []


def check(name, condition, observation):
    results.append(dict(name=name, status='passed' if condition else 'failed', observation=observation))


def static_checks():
    # Inspect all SQL interpolation call sites, allowing only LISTEN on a module string literal.
    interpolated = []
    for file in (BACK / 'app').rglob('*.py'):
        tree = ast.parse(file.read_text(encoding='utf-8-sig'))
        constants = {n.targets[0].id for n in tree.body if isinstance(n, ast.Assign)
                     and isinstance(n.targets[0], ast.Name) and isinstance(n.value, ast.Constant)
                     and isinstance(n.value.value, str) and n.value.value.isidentifier()}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            name = getattr(node.func, 'attr', getattr(node.func, 'id', ''))
            if name not in ('text', 'execute', 'exec_driver_sql', 'executemany'):
                continue
            val = node.args[0]
            if isinstance(val, ast.JoinedStr) and all(isinstance(x, ast.Constant) or
                    isinstance(x.value, ast.Name) and x.value.id in constants for x in val.values):
                continue
            if isinstance(val, (ast.JoinedStr, ast.BinOp)) or (isinstance(val, ast.Call) and getattr(val.func, 'attr', '') == 'format'):
                interpolated.append(f'{file.relative_to(BACK)}:{node.lineno}')
    check('SQL construction at ORM/driver call sites (static)', not interpolated, interpolated)
    sites = []
    for folder in ('app', 'components', 'lib'):
        for file in (ROOT / folder).rglob('*'):
            if file.suffix in ('.ts', '.tsx'):
                sites.extend((str(file.relative_to(ROOT)), line.strip()) for line in
                             file.read_text(encoding='utf-8-sig').splitlines() if 'dangerouslySetInnerHTML' in line)
    known = {'themeBootstrap', 'publicHomeSessionBootstrap'}
    check('JSX raw HTML sinks use reviewed bootstrap constants (static)', len(sites) == 2 and
          all(any('__html: ' + key + ' ' in line for key in known) for _, line in sites), [path for path, _ in sites])


def observe(client):
    actors = json.loads((BACK / 'private/release-qa/demo-accounts.json').read_text())['actors']
    for route in ('/api/v1/health', '/api/v1/config/webrtc', '/openapi.json'):
        client.get(API + route).raise_for_status()
    # Normal page navigation gives ZAP an HTML response to inspect.
    login_page = client.get('http://127.0.0.1:3000/login')
    login_page.raise_for_status()
    policy = login_page.headers.get('content-security-policy', '')
    frame = login_page.headers.get('x-frame-options', '').upper()
    check('Login page declares a content security policy', bool(policy), policy or 'Header absent')
    check('Login page limits framing', 'frame-ancestors' in policy or frame in ('DENY','SAMEORIGIN'), frame or policy or 'Headers absent')
    for role, scope in (('student', 403), ('teacher', 403), ('admin', 200)):
        client.cookies.clear()
        user = actors[role]
        login = client.post(API + '/api/v1/auth/login', json={'email': user['email'], 'password': user['password']})
        login.raise_for_status()
        cookies = login.headers.get_list('set-cookie')
        check(role + ' authentication cookie flags', len(cookies) == 2 and all(
            'httponly' in c.lower() and 'samesite=lax' in c.lower() for c in cookies), 'HttpOnly/SameSite=Lax on both cookies')
        me = client.get(API + '/api/v1/auth/me')
        check(role + ' session identity', me.status_code == 200 and me.json()['user']['id'] == user['id'], me.status_code)
        admin = client.get(API + '/api/v1/admin/settings')
        check(role + ' administrative boundary', admin.status_code == scope, admin.status_code)
        logout = client.post(API + '/api/v1/auth/logout')
        logged_out = client.get(API + '/api/v1/auth/me')
        refresh = client.post(API + '/api/v1/auth/refresh')
        check(role + ' logout clears browser session', [logout.status_code, logged_out.status_code, refresh.status_code] ==
              [200, 401, 401], [logout.status_code, logged_out.status_code, refresh.status_code])
    for origin, allowed in [('http://localhost:3000', True), ('http://localhost:19099', False)]:
        preflight = client.options(API + '/api/v1/settings/me', headers={'Origin': origin,
            'Access-Control-Request-Method': 'PATCH', 'Access-Control-Request-Headers': 'Content-Type'})
        check('Credentialed preflight ' + origin, (preflight.headers.get('access-control-allow-origin') == origin) == allowed
              and preflight.status_code == (200 if allowed else 400), preflight.status_code)


def main():
    static_checks()
    key = secrets.token_urlsafe(32)
    home = RUN / 'zap-home'
    home.mkdir(exist_ok=True)
    jars = list(TOOLS.glob('ZAP_*/zap-*.jar'))
    if len(jars) != 1:
        raise RuntimeError('Expected one ZAP installation in artifacts/qa-tools')
    with (RUN / 'zap.log').open('w', encoding='utf-8') as log, httpx.Client(trust_env=False, timeout=10,
            headers={'X-ZAP-API-Key':key}) as control:
        proc = subprocess.Popen(['java', '-Xmx512m', '-Djava.awt.headless=true', '-Dsun.net.client.defaultConnectTimeout=5000',
            '-Dsun.net.client.defaultReadTimeout=5000', '-jar', str(jars[0]), '-daemon', '-silent', '-host', '127.0.0.1',
            '-port', '18089', '-dir', str(home), '-config', 'autoupdate.checkOnStart=false',
            '-config', 'mode=safe', '-config', 'api.key=' + key],
            cwd=jars[0].parent, stdout=log, stderr=subprocess.STDOUT)
        def query(path):
            res = control.get(PROXY + '/JSON/' + path)
            res.raise_for_status()
            return res.json()
        try:
            for _ in range(240):
                if proc.poll() is not None:
                    raise RuntimeError('ZAP exited during initialization')
                try:
                    version = query('core/view/version/')['version']
                    break
                except httpx.HTTPError:
                    time.sleep(1)
            else:
                raise TimeoutError('ZAP did not become ready')
            with httpx.Client(proxy=PROXY, trust_env=False, timeout=90) as client:
                observe(client)
            time.sleep(3)
            for _ in range(120):
                if int(query('pscan/view/recordsToScan/')['recordsToScan']) == 0:
                    break
                time.sleep(1)
            else:
                raise TimeoutError('ZAP passive queue did not drain')
            alerts = query('core/view/alerts/')['alerts']
            history = query('core/view/numberOfMessages/')['numberOfMessages']
            check('ZAP inspected local HTTP messages', int(history) >= 20, int(history))
            clean = [{k:a.get(k) for k in ('pluginId', 'name', 'risk', 'confidence', 'url', 'method')} for a in alerts]
            (RUN / 'zap-alerts.json').write_text(json.dumps(dict(version=version, alerts=clean), indent=2))
        finally:
            proc.terminate()
            proc.wait(timeout=30)
            (RUN / 'security.json').write_text(json.dumps(results, indent=2))
    return int(any(row['status'] != 'passed' for row in results))


if __name__ == '__main__':
    sys.exit(main())

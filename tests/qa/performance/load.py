"""Generate a JMeter test plan, execute nine profiles, and summarize actual JTL samples."""
import csv
from collections import Counter
from contextlib import contextmanager
import json
from math import ceil
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import time
from uuid import UUID, uuid4
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime import BACK, RUN, TOOLS, environment, run

HERE = Path(__file__).resolve().parent
OUT = RUN / 'jmeter'
PLAN = HERE / 'student-reads.jmx'


def prop(parent, name, value, kind='stringProp'):
    ET.SubElement(parent, kind, name=name).text = str(value)


def build():
    root = ET.Element('jmeterTestPlan', version='1.2', properties='5.0', jmeter='5.6.3')
    tree = ET.SubElement(root, 'hashTree')
    ET.SubElement(tree, 'TestPlan', guiclass='TestPlanGui', testclass='TestPlan', testname='Local student reads')
    groups = ET.SubElement(tree, 'hashTree')
    for name in ('steady', 'burst'):
        group = ET.SubElement(groups, 'ThreadGroup', guiclass='ThreadGroupGui', testclass='ThreadGroup', testname=name)
        prop(group, 'ThreadGroup.on_sample_error', 'continue')
        for key, target, default in [('users','num_threads',10 if name == 'steady' else 0),
                                     ('ramp','ramp_time',1), ('seconds','duration',20), ('delay','delay',0)]:
            prop(group, 'ThreadGroup.' + target, '${__P(' + name + '.' + key + ',' + str(default) + ')}')
        prop(group, 'ThreadGroup.scheduler', 'true', 'boolProp')
        ctrl = ET.SubElement(group, 'elementProp', name='ThreadGroup.main_controller', elementType='LoopController')
        prop(ctrl, 'LoopController.loops', '-1')
        actions = ET.SubElement(groups, 'hashTree')
        timer = ET.SubElement(actions, 'ConstantTimer', guiclass='ConstantTimerGui', testclass='ConstantTimer', testname='Think time')
        prop(timer, 'ConstantTimer.delay', '${__P(think,200)}')
        ET.SubElement(actions, 'hashTree')
        hdr = ET.SubElement(actions, 'HeaderManager', guiclass='HeaderPanel', testclass='HeaderManager', testname='QA student')
        headers = ET.SubElement(hdr, 'collectionProp', name='HeaderManager.headers')
        item = ET.SubElement(headers, 'elementProp', name='Authorization', elementType='Header')
        prop(item, 'Header.name', 'Authorization')
        prop(item, 'Header.value', 'Bearer ${__P(' + name + '.token.${__threadNum},missing)}')
        ET.SubElement(actions, 'hashTree')
        for label, path, expected in [('Classes', 'classes', 'DEMO - Web Fundamentals'),
                                      ('Notifications', 'notifications/unread-count', '"count"'),
                                      ('Profile', 'auth/me', 'qa-load-')]:
            req = ET.SubElement(actions, 'HTTPSamplerProxy', guiclass='HttpTestSampleGui', testclass='HTTPSamplerProxy', testname=label)
            for key, val in dict(domain='127.0.0.1', port=18086, protocol='http', path='/api/v1/'+path,
                                 method='GET', connect_timeout=4000, response_timeout=15000).items():
                prop(req, 'HTTPSampler.' + key, val)
            prop(req, 'HTTPSampler.use_keepalive', 'true', 'boolProp')
            children = ET.SubElement(actions, 'hashTree')
            check = ET.SubElement(children, 'ResponseAssertion', guiclass='AssertionGui', testclass='ResponseAssertion', testname='Expected business data')
            pats = ET.SubElement(check, 'collectionProp', name='Asserion.test_strings')
            prop(pats, 'expected', expected)
            prop(check, 'Assertion.test_field', 'Assertion.response_data')
            prop(check, 'Assertion.test_type', '16', 'intProp')
            ET.SubElement(children, 'hashTree')
    ET.indent(root)
    ET.ElementTree(root).write(PLAN, encoding='utf-8', xml_declaration=True)


def accounts():
    from sqlalchemy import select
    from app.core.database import SessionLocal
    from app.core.security import create_access_token, hash_password
    from app.models.entities import User, UserRole, ClassEnrollment
    import secrets
    demo = json.loads((BACK / 'private/release-qa/demo-accounts.json').read_text())
    class_id = UUID(demo['class_id'])
    with SessionLocal() as db:
        if db.get_bind().url.database != demo['database'] or not demo['database'].startswith('ai_procto_release_qa_'):
            raise RuntimeError('QA identity mismatch')
        password = hash_password(secrets.token_urlsafe(32))
        tokens = []
        for i in range(100):
            email = f'qa-load-{i}@example.com'
            user = db.scalar(select(User).where(User.email == email))
            if user is None:
                user = User(id=uuid4(), email=email, full_name=f'QA Load {i}', password_hash=password, role=UserRole.student, is_active=True)
                db.add(user)
                db.flush()
                db.add(ClassEnrollment(id=uuid4(), class_id=class_id, student_id=user.id))
            tokens.append(create_access_token(str(user.id), 'student'))
        db.commit()
    lines = []
    for n in range(100):
        lines.extend([f'steady.token.{n+1}={tokens[n]}', f'burst.token.{n+1}={tokens[(n+2)%100]}'])
    (OUT / 'session.properties').write_text('\n'.join(lines))


def metrics(rows):
    elapsed = sorted(int(row['elapsed']) for row in rows)
    start = min(int(r['timeStamp']) for r in rows)
    end = max(int(r['timeStamp'])+int(r['elapsed']) for r in rows)
    return dict(samples=len(rows), avg_ms=round(statistics.mean(elapsed),2), p95_ms=elapsed[ceil(.95*len(rows))-1],
                rps=round(len(rows)*1000/max(1,end-start),2), errors=sum(r['success']!='true' for r in rows),
                error_pct=round(100*sum(r['success']!='true' for r in rows)/len(rows),2),
                max_threads=max(int(r['allThreads']) for r in rows))


@contextmanager
def scenario_api(logfile):
    import httpx
    import socket
    with socket.socket() as check:
        check.bind(('127.0.0.1', 18086))
    with logfile.open('w', encoding='utf-8') as log:
        proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1',
                                 '--port', '18086', '--no-access-log'], cwd=BACK, env=environment(),
                                stdout=log, stderr=subprocess.STDOUT)
        try:
            with httpx.Client(trust_env=False, timeout=3) as client:
                for _ in range(60):
                    if proc.poll() is not None:
                        raise RuntimeError('Private performance API failed to start')
                    try:
                        probe = client.get('http://127.0.0.1:18086/api/v1/health')
                        if probe.json()['data'] == {'status':'ok', 'database':'ok'}:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(.5)
                else:
                    raise TimeoutError('Private performance API did not become ready')
            yield
        finally:
            proc.terminate()
            proc.wait(timeout=30)


def main():
    import tempfile
    OUT.mkdir(exist_ok=True)
    build()
    jars = list(TOOLS.glob('apache-jmeter-*/bin/ApacheJMeter.jar'))
    if len(jars) != 1:
        raise RuntimeError('Expected one Apache JMeter installation')
    trial = Path(tempfile.mkdtemp(prefix='trial-', dir=OUT))
    summary = {}
    try:
        for mode in ('load','stress','spike'):
            run([sys.executable, __file__, 'accounts'])
            for users in (10,50,100):
                label = f'{mode}-{users}'
                spike = mode == 'spike'
                params = {'steady.users': 2 if spike else users, 'steady.ramp': 5 if mode=='load' else 1,
                    'steady.seconds': 24, 'burst.users': users-2 if spike else 0, 'burst.ramp':0,
                    'burst.delay':6, 'burst.seconds':10, 'think': 0 if mode=='stress' else 200}
                output = trial / (label + '.jtl')
                cmd = [shutil.which('java'), '-Xmx384m', '-jar', str(jars[0]), '-n', '-t', str(PLAN),
                       '-q', str(OUT / 'session.properties'), '-l', str(output), '-j', str(trial / (label+'.log')),
                       '-Jjmeter.save.saveservice.thread_counts=true', *[f'-J{k}={v}' for k,v in params.items()]]
                with scenario_api(trial / (label + '-api.log')):
                    subprocess.run(cmd, cwd=jars[0].parent, check=True)
                with output.open() as stream:
                    rows=list(csv.DictReader(stream))
                record=metrics(rows)
                record['by_endpoint']={name:metrics([r for r in rows if r['label']==name]) for name in sorted({r['label'] for r in rows})}
                record['error_codes']=dict(Counter(r['responseCode'] for r in rows if r['success']!='true'))
                record['status']='passed' if record['errors']==0 and record['max_threads']==users else 'failed'
                record['jtl']=str(output.relative_to(RUN))
                summary[label]=record
                (trial / 'summary.json').write_text(json.dumps(summary, indent=2))
                (RUN / 'performance-isolated.json').write_text(json.dumps(summary, indent=2))
    finally:
        (OUT / 'session.properties').unlink(missing_ok=True)
    return int(any(r['status']=='failed' for r in summary.values()))


if __name__ == '__main__':
    if sys.argv[1:] == ['accounts']:
        accounts()
    else:
        sys.exit(main())

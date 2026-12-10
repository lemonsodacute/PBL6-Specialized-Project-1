"""Windows QA entry point. Run with backend/.venv/Scripts/python.exe from the repository."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / 'artifacts' / 'system-qa'
SITE = RUN / 'site'
BACK = SITE / 'backend'
STATE = RUN / 'runtime.json'
TOOLS = ROOT / 'artifacts' / 'qa-tools'
API = 'http://127.0.0.1:18085'


def snapshot():
    entries = subprocess.check_output(['git', 'ls-files', '-co', '--exclude-standard', '-z'], cwd=ROOT)
    for raw in entries.decode().split('\0'):
        if not raw:
            continue
        path = Path(raw)
        if path.parts[0].startswith('.') and raw not in {'.env.example', '.gitignore'}:
            continue
        if path.parts[:2] == ('tests', 'qa') or raw == 'DEV_ACCOUNTS.md':
            continue
        source = ROOT / path
        if source.is_file():
            (SITE / path).parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(source, SITE / path)
    for source in (ROOT / 'backend/models/face').glob('*.onnx'):
        shutil.copy2(source, BACK / 'models/face' / source.name)
    (BACK / 'uploads').mkdir(exist_ok=True)
    for location, target in [(SITE / 'node_modules', ROOT / 'node_modules'), (BACK / '.venv', ROOT / 'backend/.venv')]:
        if not location.exists():
            subprocess.run(['cmd', '/c', 'mklink', '/J', str(location), str(target)], check=True)


def local_server():
    from dotenv import dotenv_values
    from sqlalchemy.engine import make_url
    url = make_url(os.environ.get('QA_POSTGRES_URL') or dotenv_values(ROOT / 'backend/.env')['DATABASE_URL'])
    if not url.drivername.startswith('postgresql') or url.host not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('A loopback PostgreSQL server is required')
    return url.set(database='postgres')


def environment():
    data = json.loads(STATE.read_text())
    name = data['database']
    if not re.fullmatch(r'ai_procto_release_qa_[0-9a-f]{16}', name):
        raise ValueError('Unexpected QA database')
    env = os.environ.copy()
    env.update(DATABASE_URL=local_server().set(database=name).render_as_string(hide_password=False),
               ENVIRONMENT='test', JWT_SECRET=data['secret'], COOKIE_SECURE='false',
               QUESTION_GENERATION_API_KEY='', QUESTION_GENERATION_BASE_URL='', LIVEKIT_URL='',
               LIVEKIT_API_KEY='', LIVEKIT_API_SECRET='', STUDENT_CARD_OCR_AUTOSTART='false',
               CORS_ORIGINS=json.dumps(['http://localhost:3000', 'http://127.0.0.1:3000']),
               PYTHONIOENCODING='utf-8', PYTHONPATH=os.pathsep.join(map(str, [BACK, TOOLS / 'python'])),
               NEXT_PUBLIC_API_URL=API.replace('127.0.0.1', 'localhost'), NEXT_TELEMETRY_DISABLED='1',
               PLAYWRIGHT_BASE_URL='http://localhost:3000', PLAYWRIGHT_CHANNEL='chrome',
               SUPPORT_CHAT_API_URL=API.replace('127.0.0.1', 'localhost') + '/api/v1',
               COVERAGE_FILE=str(RUN / '.coverage'), PLAYWRIGHT_JSON_OUTPUT_FILE=str(RUN / 'playwright.json'))
    return env


def prepare():
    from sqlalchemy import create_engine, text
    RUN.mkdir(parents=True, exist_ok=True)
    if STATE.exists():
        raise SystemExit('QA runtime exists. Use its commands, or archive the run before preparing again.')
    snapshot()
    name = 'ai_procto_release_qa_' + uuid4().hex[:16]
    engine = create_engine(local_server(), isolation_level='AUTOCOMMIT', connect_args={'connect_timeout': 5})
    with engine.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    engine.dispose()
    STATE.write_text(json.dumps(dict(database=name, secret=secrets.token_urlsafe(48))))
    run([sys.executable, '-m', 'alembic', 'upgrade', 'head'])
    run([sys.executable, '-m', 'scripts.seed_release_demo'])


def run(args, cwd=BACK, extra=None):
    env = environment()
    env.update(extra or {})
    subprocess.run(list(map(str, args)), cwd=cwd, env=env, check=True)


def prepare_fixtures(fresh_proctor=False):
    path = BACK / 'private/release-qa'
    classroom = path / 'classroom-e2e.json'
    if not classroom.exists():
        run([sys.executable, '-m', 'scripts.classroom_e2e_fixture'], extra={'CLASSROOM_FIXTURE_PATH': str(classroom)})
    if fresh_proctor or not (path / 'proctor-fixture.json').exists():
        run([sys.executable, '-m', 'scripts.proctoring_e2e_fixture'])
    return classroom


def provision_ocr():
    interpreter = ROOT / 'backend/.venv-ocr'
    source = ROOT / 'backend/models/ocr/tessdata'
    if not (interpreter/'Scripts/python.exe').is_file() or not (source/'manifest.json').is_file():
        return False
    target = BACK / '.venv-ocr'
    if not target.exists():
        subprocess.run(['cmd','/c','mklink','/J',str(target),str(interpreter)],check=True)
    data = BACK/'models/ocr/tessdata'
    data.mkdir(parents=True,exist_ok=True)
    for name in ('eng.traineddata','vie.traineddata','manifest.json'):
        shutil.copy2(source/name,data/name)
    return True


def sfu_environment():
    private = RUN / 'sfu-secret'
    if not private.exists():
        return {}
    return dict(LIVEKIT_URL='ws://127.0.0.1:17880', LIVEKIT_API_URL='http://127.0.0.1:17880',
                LIVEKIT_API_KEY='qa-local', LIVEKIT_API_SECRET=private.read_text())


def sfu():
    binary = ROOT / 'backend/private/livekit/livekit-server.exe'
    if not binary.is_file():
        raise SystemExit('Missing local LiveKit Windows binary')
    private = RUN / 'sfu-secret'
    if not private.exists():
        private.write_text(secrets.token_urlsafe(42))
    conf = {'port':17880,'bind_addresses':['127.0.0.1'],
            'rtc':{'node_ip':'127.0.0.1','use_external_ip':False,'enable_loopback_candidate':True,
                   'tcp_port':17881,'port_range_start':51200,'port_range_end':51250},
            'room':{'auto_create':False,'enable_remote_unmute':False},
            'keys':{'qa-local':private.read_text()},'webhook':{'api_key':'qa-local',
            'urls':[API+'/api/v1/live-classes/provider-webhook']},'logging':{'level':'warn'}}
    # JSON is a valid YAML representation.
    config = RUN / 'sfu.yaml'
    config.write_text(json.dumps(conf))
    run([binary, '--config',config], RUN)


def backend(unit=False):
    # Honour the repository's unittest load_tests hooks and avoid collecting inherited tests twice.
    flags = 'RUN_RELEASE_POSTGRES IDENTITY_TEST_POSTGRES CARD_PROFILE_TEST_POSTGRES AVATAR_TEST_POSTGRES QUALITY_RATING_TEST_POSTGRES RUN_SETTINGS_POSTGRES_TESTS SUPPORT_LIFECYCLE_TEST_POSTGRES EXAM_ENTRY_TEST_POSTGRES PROCTOR_POSTGRES_TESTS CLASSROOM_POSTGRES_E2E'
    cmd = [sys.executable, '-m', 'coverage']
    dest = RUN / ('unit' if unit else 'backend-final')
    dest.mkdir(exist_ok=True)
    env = {'COVERAGE_FILE': str(dest / '.coverage')}
    if not unit:
        # The disposable proctor attempt has a one-hour deadline relative to seed time.
        env.update({flag: '1' for flag in flags.split()}, CLASSROOM_FIXTURE_PATH=str(prepare_fixtures(fresh_proctor=True)))
        if provision_ocr():
            env['RUN_LOCAL_OCR_SMOKE']='1'
        worker = ROOT / 'backend/.venv-proctor/Scripts/python.exe'
        if worker.exists():
            env['QA_WORKER_PYTHON'] = str(worker)
            if (ROOT/'backend/proctor_worker/yolo_runtime/.venv/Scripts/python.exe').is_file():
                env['QA_INFERENCE_TEST']='1'
    try:
        run(cmd + ['run', '--source=app', ROOT / 'tests/qa/backend_suite.py', dest, 'unit' if unit else 'all'], extra=env)
    finally:
        if not unit:
            extra_files=[dest/'.coverage-migrations']
            if env.get('QA_INFERENCE_TEST')=='1':
                extra_files.append(RUN/'worker-http/.coverage')
            present=[path for path in extra_files if path.is_file()]
            if present:
                run(cmd + ['combine','--append','--keep',*present],extra=env)
        run(cmd + ['json', '-o', dest / 'coverage.json'], extra=env)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'api', 'web', 'build', 'serve', 'browser', 'backend', 'unit', 'seed', 'migrate', 'sfu', 'fixtures','case','ocr'])
    parser.add_argument('args', nargs='*')
    args = parser.parse_args()
    if args.action == 'prepare':
        prepare()
    elif args.action in ('backend','unit'):
        backend(unit=args.action == 'unit')
    elif args.action == 'migrate':
        run([sys.executable, '-m', 'alembic', 'upgrade', 'head'])
    elif args.action == 'seed':
        run([sys.executable, '-m', 'scripts.seed_release_demo'])
    elif args.action == 'fixtures':
        prepare_fixtures()
    elif args.action == 'ocr':
        if not provision_ocr():
            raise SystemExit('Missing local OCR interpreter or tessdata')
        destination=RUN/'ocr'
        destination.mkdir(exist_ok=True)
        run([sys.executable, ROOT/'tests/qa/backend_suite.py',destination,'ocr'], extra={'RUN_LOCAL_OCR_SMOKE':'1'})
    elif args.action == 'case':
        if not args.args or not all(re.fullmatch(r'tests\.test_\w+(?:\.\w+)*', name) for name in args.args):
            raise SystemExit('Supply a unittest module, class or method name')
        flags = 'RUN_RELEASE_POSTGRES IDENTITY_TEST_POSTGRES CARD_PROFILE_TEST_POSTGRES AVATAR_TEST_POSTGRES QUALITY_RATING_TEST_POSTGRES RUN_SETTINGS_POSTGRES_TESTS SUPPORT_LIFECYCLE_TEST_POSTGRES EXAM_ENTRY_TEST_POSTGRES PROCTOR_POSTGRES_TESTS CLASSROOM_POSTGRES_E2E'
        run([sys.executable, '-m', 'unittest', '-v', *args.args],
            extra={**{flag:'1' for flag in flags.split()},'CLASSROOM_FIXTURE_PATH':str(prepare_fixtures())})
    elif args.action == 'sfu':
        sfu()
    elif args.action == 'api':
        run([sys.executable, '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '18085', '--no-access-log'],
            extra=sfu_environment())
    elif args.action == 'web':
        run(['node', ROOT / 'node_modules/next/dist/bin/next', 'dev', '-H', '127.0.0.1', '-p', '3000'], SITE)
    elif args.action == 'build':
        run(['node', ROOT / 'node_modules/next/dist/bin/next', 'build'], SITE, {'CIRCLE_NODE_TOTAL': '2'})
    elif args.action == 'serve':
        run(['node', ROOT / 'node_modules/next/dist/bin/next', 'start', '-H', '127.0.0.1', '-p', '3000'], SITE)
    elif args.action == 'browser':
        label = os.environ.get('QA_BROWSER_RUN', 'production')
        if not re.fullmatch('[a-z0-9-]+', label):
            raise ValueError('Invalid test run label')
        directory = RUN / ('browser-' + label)
        directory.mkdir(exist_ok=True)
        run(['node', ROOT / 'node_modules/@playwright/test/cli.js', 'test', '--workers=1',
             '--reporter=line,json,' + str(ROOT / 'tests/qa/browser-reporter.cjs'),
             '--output', directory / 'attachments', *args.args], SITE,
            {'RELEASE_REAL_E2E': '1', 'SUPPORT_CHAT_LIVE_E2E': '1', 'PLAYWRIGHT_APP_ENV': 'production',
             'PLAYWRIGHT_JSON_OUTPUT_FILE': str(directory / 'playwright.json'),
             'CLASSROOM_REAL_E2E': '1' if sfu_environment() else '0',
             'CLASSROOM_FIXTURE_PATH':str(BACK / 'private/release-qa/classroom-e2e.json'),
             'CLASSROOM_API_URL': API.replace('127.0.0.1','localhost') + '/api/v1',
             'QA_BROWSER_CASES':str(directory / 'cases.jsonl')})

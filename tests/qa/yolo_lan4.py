"""Run local YOLO integration and related regression against the QA database config."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
import psutil

from runtime import ROOT, TOOLS, environment

backend = ROOT / 'backend'
output = Path(os.environ.get('QA_YOLO_OUTPUT_DIR', ROOT / 'artifacts/yolo-lan4'))
output.mkdir(exist_ok=True, parents=True)
env = environment()
env.update(PYTHONPATH=os.pathsep.join(map(str, [backend, TOOLS/'python'])),
           PROCTOR_WORKER_HTTP_TESTS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1',
           YOLO_CONFIG_DIR=str(output/'yolo-settings'))
python = backend/'.venv/Scripts/python.exe'
worker_python = backend/'.venv-proctor/Scripts/python.exe'


def run_tests(modules, name, interpreter=python):
    with (output/name).open('w', encoding='utf-8') as log:
        return subprocess.call([str(interpreter), '-m', 'unittest', '-v', *modules],
                               cwd=backend, env=env, stdout=log, stderr=subprocess.STDOUT)


def main():
    with socket.socket() as port:
        if port.connect_ex(('127.0.0.1', 8765)) == 0:
            raise RuntimeError('Worker port already occupied. Stop the existing worker before this test.')
    subprocess.run([str(worker_python), '-m', 'proctor_worker', '--init-key'], cwd=backend, env=env, check=True)
    key = (backend/'private/proctor-worker.key').read_text().strip()
    statuses = {}
    with (output/'worker.log').open('w', encoding='utf-8') as log:
        process = subprocess.Popen([str(worker_python), '-m', 'proctor_worker'], cwd=backend, env=env,
                                   stdout=log, stderr=subprocess.STDOUT)
        try:
            with httpx.Client(base_url='http://127.0.0.1:8765', timeout=15, trust_env=False,
                              headers={'X-Proctor-Worker-Key': key}) as client:
                deadline = time.monotonic()+180
                while time.monotonic()<deadline and process.poll() is None:
                    try:
                        response = client.get('/health')
                        response.raise_for_status()
                        if response.json().get('model_loaded'):
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(1)
                else:
                    raise RuntimeError('Worker readiness failed. See worker.log')
                (output/'health.json').write_text(json.dumps(response.json(), indent=2))
                sys.path.insert(0, str(backend))
                from proctor_worker.protocol import Objects
                from proctor_worker.yolo_model import LABELS, VALIDATION_IMAGE
                from PIL import Image
                from io import BytesIO
                observations=[]
                for source in sorted(VALIDATION_IMAGE.parent.glob('val_batch*_labels.jpg')):
                    buffer=BytesIO()
                    with Image.open(source) as image:
                        image.thumbnail((640,640))
                        image.convert('RGB').save(buffer,format='JPEG',quality=75)
                    response=client.post('/infer',params={'module':'object_detection'},content=buffer.getvalue(),
                                         headers={'Content-Type':'image/jpeg'})
                    response.raise_for_status()
                    raw=response.json()
                    objects=Objects.model_validate(raw['object_detection'])
                    assert objects.status=='OK'
                    observations.append({'image':source.name,'result':objects.model_dump()})
                (output/'inference.json').write_text(json.dumps({'labels':dict(enumerate(LABELS)),
                    'observations':observations},indent=2))
            statuses['real_worker']=run_tests(['tests.test_local_worker_http'],'integration.log')
        finally:
            if process.poll() is None:
                children=psutil.Process(process.pid).children(recursive=True)
                for child in children:
                    try:
                        child.terminate()
                    except psutil.NoSuchProcess:
                        pass
                process.terminate()
                process.wait(timeout=15)
                psutil.wait_procs(children,timeout=10)
    modules=['test_yolo_lan4','test_local_worker_policy','test_live_proctor_pipeline','test_proctor_adapters',
             'test_proctor_alerts','test_proctor_evidence','test_proctor_lock','test_worker_isolation',
             'test_gaze_regressions','test_gaze_window']
    statuses['regression']=run_tests(['tests.'+name for name in modules],'regression.log')
    statuses['geometry']=run_tests(['tests.test_gaze_geometry'],'geometry.log',worker_python)
    (output/'status.json').write_text(json.dumps(statuses,indent=2))
    print(json.dumps(statuses))
    return int(any(statuses.values()))


if __name__=='__main__':
    sys.exit(main())

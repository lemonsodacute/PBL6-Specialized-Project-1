"""Run the repository's prerecorded inference test with a private loopback worker."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from runtime import BACK, ROOT, RUN, environment


def main():
    import psutil
    dest=RUN/'worker-http'
    dest.mkdir(exist_ok=True)
    (dest/'backend.jsonl').write_text('',encoding='utf-8')
    python=ROOT/'backend/.venv-proctor/Scripts/python.exe'
    relative=Path('proctor_worker/yolo_runtime/.venv')
    interpreter=ROOT/'backend'/relative
    local=BACK/relative
    if not (interpreter/'Scripts/python.exe').exists() or not python.exists():
        raise RuntimeError('Install the local inference dependencies listed in proctor_worker/README.md')
    if not local.exists():
        subprocess.run(['cmd','/c','mklink','/J',str(local),str(interpreter)],check=True)
    with socket.socket() as sock:
        if sock.connect_ex(('127.0.0.1',8765))==0:
            raise RuntimeError('Port 8765 is already occupied by another process')
    env=environment()
    env.update(PROCTOR_WORKER_HTTP_TESTS='1', OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',
               COVERAGE_FILE=str(dest/'.coverage'),YOLO_CONFIG_DIR=str(dest/'yolo-settings'))
    subprocess.run([python,'-m','proctor_worker','--init-key'],cwd=BACK,env=env,check=True)
    key=(BACK/'private/proctor-worker.key').read_text(encoding='ascii').strip()
    with (dest/'service.log').open('w',encoding='utf-8') as log:
        process=subprocess.Popen([python,'-m','proctor_worker'],cwd=BACK,env=env,stdout=log,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+180
            health=Request('http://127.0.0.1:8765/health',headers={'x-proctor-worker-key':key})
            while process.poll() is None and time.monotonic()<deadline:
                try:
                    with urlopen(health,timeout=2) as response:
                        state=json.load(response)
                    if state.get('model_loaded') and state.get('gaze')!='UNAVAILABLE':
                        break
                except (OSError,URLError):
                    pass
                time.sleep(1)
            else:
                raise RuntimeError('Local inference worker failed its readiness check. See worker-http/service.log')
            return subprocess.call([sys.executable,'-m','coverage','run','--source=app',
                str(ROOT/'tests/qa/backend_suite.py'),str(dest),'worker-http'],cwd=BACK,env=env)
        finally:
            if process.poll() is None:
                owned=psutil.Process(process.pid)
                children=owned.children(recursive=True)
                for child in children:
                    try:
                        child.terminate()
                    except psutil.NoSuchProcess:
                        pass
                process.terminate()
                process.wait(timeout=15)
                psutil.wait_procs(children,timeout=10)


if __name__=='__main__':
    sys.exit(main())

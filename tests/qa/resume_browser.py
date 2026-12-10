"""Resume missing browser cases while retaining the original run's evidence."""
import json
import os
import subprocess
import sys
from runtime import ROOT, RUN

original=RUN/'browser-serial'
plan={r['id']:r for r in json.loads((original/'cases.jsonl.planned.json').read_text(encoding='utf-8'))}
done={}
for directory in [RUN/'browser-business',RUN/'browser-production',original,*sorted(RUN.glob('browser-resume-*'))]:
    listed=directory/'cases.jsonl.planned.json'
    if directory.name.startswith('browser-resume-') and listed.exists():
        plan.update({r['id']:r for r in json.loads(listed.read_text(encoding='utf-8'))})
    file=directory/'cases.jsonl'
    if file.exists():
        done.update({r['id']:r for r in map(json.loads,file.read_text(encoding='utf-8').splitlines())
                     if r['status']!='interrupted'})
selectors=sorted({f"{r['file']}:{r['line']}" for r in plan.values() if r['id'] not in done})
if not any(r['file']=='qa-account-roundtrip.spec.ts' for r in plan.values()):
    selectors.append('qa-account-roundtrip.spec.ts')
if not selectors:
    print('All planned cases have recorded outcomes')
    sys.exit(0)
label='resume-'+str(len(list(RUN.glob('browser-resume-*')))+1)
env=os.environ.copy()
env['QA_BROWSER_RUN']=label
print(f'{len(selectors)} file/line selectors in {label}',flush=True)
sys.exit(subprocess.call([sys.executable,str(ROOT/'tests/qa/runtime.py'),'browser',*selectors],env=env))

"""Inventory working-tree sources, business documents and the mounted HTTP contract."""
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
from urllib.request import urlopen
from urllib.parse import urlparse

from runtime import API, ROOT, SITE

OUT = Path(__file__).parent / 'results' / 'scope.json'
METHODS = {'get','post','put','patch','delete','head','options'}


def ops(spec):
    base = urlparse(spec.get('servers',[{'url':'/'}])[0]['url']).path.rstrip('/')
    return {m.upper()+' '+re.sub(r'\{[^}]+\}', '{}', base+p)
            for p, methods in spec['paths'].items() for m in methods if m in METHODS}


def main():
    with urlopen(API+'/openapi.json',timeout=10) as response:
        live=json.load(response)
    checked=json.loads((SITE/'openapi.json').read_text(encoding='utf-8-sig'))
    live_ops=ops(live)
    contract=ops(checked)
    frontend=sorted('/'+str(f.parent.relative_to(SITE/'app')).replace('\\','/').strip('.') for f in (SITE/'app').rglob('page.tsx'))
    groups=Counter(op.get('tags',['system'])[0] for path in live['paths'].values() for m,op in path.items() if m in METHODS)
    # Use Git's project file list to avoid walking dependency junctions and runtime data.
    paths=sorted({name for name in subprocess.check_output(
        ['git','ls-files','-co','--exclude-standard','-z'],cwd=ROOT).decode().split('\0')
        if name and not name.startswith(('tests/qa/','.agents/','.codex/')) and (SITE/name).is_file()})
    docs = {name:re.findall(r'^#{1,2} (.+)',(SITE/name).read_text(encoding='utf-8-sig'),re.M)
            for name in paths if name.lower().endswith('.md')}
    config = {}
    for name in paths:
        file=SITE/name
        if (file.suffix in ('.toml','.ini','.yaml','.yml') or file.name.startswith(('requirements','Dockerfile'))
                or file.name in {'.env.example','package.json','package-lock.json','tsconfig.json','openapi.json'}
                or '.config.' in file.name or name=='backend/app/core/config.py'):
            raw=file.read_bytes()
            config[name]={'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}
            if file.name=='.env.example':
                config[name]['keys']=re.findall(r'^([A-Z][A-Z0-9_]*)=',raw.decode('utf-8-sig'),re.M)
    sources={}
    for folder in ['backend/app','backend/proctor_worker','backend/scripts','backend/alembic','backend/tests',
                   'app','components','lib','types','scripts','infra','mock','tests/e2e']:
        files=sorted(SITE/name for name in paths if name.startswith(folder+'/') and (SITE/name).suffix in
                     {'.py','.ts','.tsx','.css','.sql','.yaml','.yml','.cjs','.mjs','.ps1'})
        records=[]
        for f in files:
            source=f.read_text(encoding='utf-8-sig')
            record={'path':f.relative_to(SITE).as_posix(), 'lines': len(source.splitlines())}
            if f.suffix=='.py':
                tree=ast.parse(source)
                record['definitions'] = [node.name for node in tree.body if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef))]
            records.append(record)
        sources[folder]=records
    aliases=['POST /api/v1/attempts/start','POST /api/v1/attempts/{attempt_id}/answers','PUT /api/v1/answers/{answer_id}/grade']
    endpoints={'paths':len(live['paths']),'documented_operations':len(live_ops),
               'hidden_aliases':aliases,'versioned_contract_operations':len(contract),
               'live_only':sorted(live_ops-contract),'file_only':sorted(contract-live_ops),
               'groups':dict(sorted(groups.items()))}
    output={'sources':sources, 'documents':docs, 'configurations':config,
            'snapshot_file_count':len(paths), 'pages':frontend,'http':endpoints}
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:len(v) for k,v in sources.items()}))
    print(len(frontend),len(docs),len(live_ops),len(contract),len(live_ops-contract),len(contract-live_ops))


if __name__=='__main__':
    main()

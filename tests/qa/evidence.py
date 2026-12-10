"""Export shareable case outcomes and coverage from actual tool outputs. Keep raw traces private."""
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from runtime import RUN

OUT = Path(__file__).parent / 'results'
OUT.mkdir(exist_ok=True)
rows = []
ansi = re.compile(r'\x1b\[[0-9;]*m')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def lines(path):
    return [json.loads(x) for x in path.read_text(encoding='utf-8').splitlines()]


def tidy(value):
    s = ansi.sub('', str(value))
    s = re.sub(r'[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{15,}', '[redacted]', s)
    s = re.sub(r'data:image/[^ ]{12,}', '[image]', s)
    return ' '.join(s.split())[:350]


def record(layer, module, name, status, reason=''):
    if status == 'skipped' and re.search(r'private|real.card|real .*fixture|provisioned loopback|real AI quota|real generated drafts|real Egress worker', str(reason),re.I):
        status='blocked'
    rows.append([layer, module, name, status, tidy(reason)])


def backend(layer, directory):
    for r in lines(directory / 'backend.jsonl'):
        parts = r['test'].removeprefix('tests.').split('.')
        status = {'error':'failed'}.get(r['status'],r['status'])
        reason = r['reason']
        if status == 'failed':
            detail = reason.strip().splitlines()
            reason = next((x for x in reversed(detail) if re.search(r'^(\w+\.)*\w+(Error|Exception):', x)), detail[-1])
        record(layer,parts[0],'.'.join(parts[1:]),status,reason)
    return read(directory / 'coverage.json')


def coverage(data):
    values = defaultdict(lambda: [0,0])
    for filename, file in data['files'].items():
        ns = filename.replace('\\','/').split('/')
        for group in ['app (all)', '/'.join(ns[:2]) if len(ns)>2 else 'app top-level']:
            values[group][0] += file['summary']['covered_lines']
            values[group][1] += file['summary']['num_statements']
    return {g: {'covered':n,'statements':d,'percent':round(100*n/d,2) if d else None} for g,(n,d) in sorted(values.items())}


def browser(directory):
    plan = {r['id']:r for r in read(directory / 'cases.jsonl.planned.json')}
    cases = {}
    # Retain completed results from earlier production runs of the same snapshot.
    # Later results win, including regressions. A missing result is never a pass.
    for path in dict.fromkeys([RUN/'browser-business', RUN/'browser-production', directory,*sorted(RUN.glob('browser-resume-*'))]):
        if path.name.startswith('browser-resume-') and (path/'cases.jsonl.planned.json').exists():
            plan.update({r['id']:r for r in read(path/'cases.jsonl.planned.json')})
        evidence = path / 'cases.jsonl'
        if evidence.exists():
            cases.update({r['id']:r for r in lines(evidence) if r['status'] != 'interrupted'})
    for entry in plan.values():
        r = cases.get(entry['id'], {})
        status = r.get('status','pending')
        status = {'timedOut':'failed','interrupted':'blocked'}.get(status,status)
        reason = r.get('error') or ' '.join(str(a.get('description','')) for a in r.get('reasons',[]))
        if status=='skipped' and r.get('expected')=='passed' and not reason:
            status,reason='blocked','Runner skipped a dependent test without an explicit skip annotation'
        record('Playwright', entry['file'], entry['test'] + ' (L' + str(entry['line']) + ')', status,reason)


def write_http_matrix(full_backend):
    collection = read(Path(__file__).parent / 'api/ai-procto.postman_collection.json')
    operations = sorted({case['name'] for group in collection['item'] if group['name'].startswith('Contract /')
                         for case in group['item']}, key=lambda op:(op.count('{'),-len(op)))
    backend_counts = defaultdict(Counter)
    network_counts = defaultdict(Counter)
    for r in read(full_backend/'http-observations.json'):
        backend_counts[r['operation']][str(r['status'])] += r['requests']
    for item in read(RUN/'newman-requests.json'):
        for operation in operations:
            method,path = operation.split(' ',1)
            if method == item['method'] and re.fullmatch(re.sub(r'\{[^}]+\}', '[^/]+',path),item['path']):
                network_counts[operation][str(item['status'])] += 1
                break
    positive = Counter()
    with (OUT/'http-operations.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['operation','newman_status_counts','backend_testclient_status_counts','observed_2xx'])
        for operation in sorted(operations):
            http=network_counts[operation]
            app=backend_counts[operation]
            live=any(s.startswith('2') for s in http)
            internal=any(s.startswith('2') for s in app)
            positive['newman_2xx']+=live
            positive['either_2xx']+=live or internal
            positive['newman_exercised']+=bool(http)
            writer.writerow([operation,dict(http),dict(app),live or internal])
    return dict(positive,total=len(operations))


def write_failures():
    with (OUT/'failures.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['suite','module','case','severity_or_triage','evidence','replay','interpretation_and_next_check'])
        for suite,module,case,status,reason in rows:
            if status!='failed':
                continue
            if suite=='Playwright':
                line = re.search(r'\(L(\d+)\)$',case)
                replay = f'python tests/qa/runtime.py browser {module}:{line[1]}' if line else module
                severity = 'Cần đối chiếu đặc tả UI'
                if 'strict mode violation' in reason:
                    note='Locator khớp nhiều phần tử. Đối chiếu accessibility snapshot và giới hạn locator theo vùng nghiệp vụ.'
                elif 'rgb(' in reason or 'px"' in reason:
                    note='Giá trị CSS quan sát được khác assertion. Đối chiếu token thiết kế ở đúng theme và viewport.'
                elif 'Timeout' in reason or 'waiting for' in reason or 'toBeVisible' in reason:
                    note='Bước chờ UI không đạt điều kiện. Xem ảnh, cây accessibility và response của bước trước khi quy lỗi cho giao diện hay fixture.'
                else:
                    note='Đối chiếu Expected/Received trong trace với dữ liệu fixture, quyền vai trò và đặc tả của spec.'
            elif suite in ('Unit','Backend regression'):
                replay = f'python tests/qa/runtime.py case tests.{module}.{case}'
                severity = {'test_gemini_provider':'Trung bình, fallback tạo câu hỏi',
                            'test_identity_migrations':'Trung bình, hợp đồng mã lỗi',
                            'test_release_configuration':'Thấp, hợp đồng cấu hình dev'}.get(module,'Cần đối chiếu test và nghiệp vụ')
                note={'test_gemini_provider':'Kiểm tra loại nội dung gửi ở lần thử kế tiếp khi nhà cung cấp từ chối ảnh.',
                      'test_identity_migrations':'Đối chiếu mã lỗi của frontend và API sau migration trên DB QA.',
                      'test_release_configuration':'Đối chiếu danh sách origin cho phép trong template và hợp đồng dev.'}.get(module,'Chạy riêng ca và đối chiếu với lần chạy toàn bộ để phát hiện trạng thái dùng chung.')
            elif suite=='JMeter':
                replay='python tests/qa/performance/load.py'
                severity='Cao trong cấu hình tải đã đo'
                note='QueuePool chạm giới hạn ở mức tải 100. Đối chiếu JTL và log cùng trial, đo thời gian giữ kết nối.'
            elif suite=='Security':
                replay='python tests/qa/security/passive.py'
                severity='Trung bình (ZAP)'
                note='Kiểm tra header của HTML /login ở bản build production và cấu hình header tại lớp phục vụ giao diện.'
            else:
                replay='python tests/qa/api/collection.py'
                severity='Cần kiểm tra hợp đồng API'
                note='So sánh trạng thái xác thực và thứ tự tạo dữ liệu với request trong bộ Postman.'
            writer.writerow([suite,module,case,severity,reason,replay,note])


def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--backend-directory',default='backend-final')
    args=parser.parse_args()
    if not re.fullmatch(r'backend-[a-z0-9-]+',args.backend_directory):
        parser.error('Use a local QA backend results folder')
    full_backend=RUN/args.backend_directory
    measured = {}
    unit_gaps=[]
    for group, path in [('Unit',RUN/'unit'), ('Backend regression',full_backend)]:
        if (path/'backend.jsonl').stat().st_mtime > (path/'coverage.json').stat().st_mtime:
            raise RuntimeError('Backend execution still in progress: '+path.name)
        report=backend(group,path)
        measured[group] = coverage(report)
        if group=='Unit':
            for filename,item in report['files'].items():
                filename=filename.replace('\\','/')
                if filename.startswith('app/services/'):
                    unit_gaps.append(dict(file=filename,missing=item['summary']['missing_lines'],
                                          statements=item['summary']['num_statements']))
    browser(RUN / ('browser-serial' if (RUN/'browser-serial/cases.jsonl.planned.json').exists() else 'browser-production'))
    for suite in ET.parse(RUN / 'newman.xml').findall('.//testsuite'):
        for case in suite.findall('testcase'):
            failed = case.find('failure')
            if failed is None:
                failed = case.find('error')
            record('Newman', suite.attrib['name'].rsplit(' / ',1)[0],case.attrib['name'],
                   'failed' if failed is not None else 'passed', failed.get('message','') if failed is not None else '')
    perf = read(RUN / 'performance-isolated.json')
    for name,r in perf.items():
        record('JMeter',name.split('-')[0],name,r['status'],f"{r['errors']}/{r['samples']} sample errors; peak={r['max_threads']}")
    for r in read(RUN / 'security.json'):
        record('Security','QA controls',r['name'],r['status'],r['observation'])
    with (OUT / 'cases.csv').open('w', encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['suite','module','case','outcome','observation'])
        writer.writerows(rows)
    totals = {suite:dict(Counter(r[3] for r in rows if r[0]==suite)) for suite in sorted({r[0] for r in rows})}
    write_failures()
    output = dict(counts=totals,coverage=measured,unit_service_gaps=sorted(unit_gaps,key=lambda item:-item['missing']),
                  performance=perf,http=write_http_matrix(full_backend),zap=read(RUN / 'zap-alerts.json'))
    (OUT / 'measurements.json').write_text(json.dumps(output,indent=2,ensure_ascii=False),encoding='utf-8')
    from report import render
    render(output,rows,read(OUT/'scope.json'),OUT.parent)
    print(json.dumps(totals))


if __name__ == '__main__':
    main()

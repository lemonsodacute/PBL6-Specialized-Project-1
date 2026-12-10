"""Create replayable Postman folders from the running QA API and add data-bearing workflows."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime import API, BACK, RUN, environment

HERE = Path(__file__).resolve().parent
COLLECTION = HERE / 'ai-procto.postman_collection.json'
ENV = HERE / 'local.postman_environment.json'
groups = {}


def save(file, data):
    file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def case(group, name, method, path, status, checks=(), body=None, role=None):
    headers = []
    req = {'method': method.upper(), 'header': headers, 'url': '{{baseUrl}}' + path,
           'protocolProfileBehavior': {'disableCookies': True}}
    if role:
        headers.append({'key': 'Authorization', 'value': 'Bearer {{' + role + 'Token}}'})
    if body is not None:
        headers.append({'key': 'Content-Type', 'value': 'application/json'})
        req['body'] = {'mode': 'raw', 'raw': json.dumps(body)}
    lines = [f'pm.response.to.have.status({status});', *checks]
    if status >= 400 and status != 405:
        lines.append("pm.expect(pm.response.json().error.code).to.be.a('string').and.not.empty;")
    groups.setdefault(group, []).append({'name': name, 'request': req,
        'protocolProfileBehavior': {'disableCookies': True, 'followRedirects': False},
        'event': [{'listen': 'test', 'script': {'type': 'text/javascript',
        'exec': ['pm.test(pm.info.requestName, function () {', *['  ' + line for line in lines], '});']}}]})


def examination_workflow():
    group = 'Teacher assigns an exam and grades the student submission'

    def step(name, method, path, role, checks, body=None, status=200):
        case(group, name, method, '/api/v1' + path, status, checks, body, role)

    def store_id(key):
        return ["pm.expect(pm.response.json().data.id).to.match(/^[0-9a-f-]{36}$/);",
                f"pm.collectionVariables.set('{key}', pm.response.json().data.id);"]

    step('Create a class for this run', 'post','/classes','teacher',store_id('flowClass'), {'name':'QA Newman class'})
    step('Rename the class','patch','/classes/{{flowClass}}','teacher',
         ["pm.expect(pm.response.json().data.name).to.equal('QA renamed class');"], {'name':'QA renamed class'})
    step('Enroll the student','post','/classes/{{flowClass}}/enrollments','teacher',
         ["pm.expect(pm.response.json().data.student_id).to.equal(pm.environment.get('studentId'));"],
         {'student_id':'{{studentId}}'})
    step('Student reads renamed class after enrollment','get','/classes/{{flowClass}}','student',
         ["pm.expect(pm.response.json().data.name).to.equal('QA renamed class');"])
    step('Create exam bank','post','/question-banks','teacher',store_id('flowBank'),{'name':'QA exam source'})
    step('Write an essay question','post','/question-banks/{{flowBank}}/questions','teacher',store_id('flowQuestion'),
         {'question_bank_id':'{{flowBank}}','type':'essay','content':'QA Explain latency','default_points':2})
    step('Read question by ID','get','/question-banks/questions/{{flowQuestion}}','teacher',
         ["pm.expect(pm.response.json().data.content).to.equal('QA Explain latency');"])
    step('Create a choice question for practice','post','/question-banks/{{flowBank}}/questions','teacher',store_id('flowChoice'),
         {'question_bank_id':'{{flowBank}}','type':'mcq_single','content':'Which tool measures browser flows?',
          'topic':'QA-{{flowBank}}','options_json':{'options':[{'id':'a','text':'Playwright'},{'id':'b','text':'JUnit'}]},
          'correct_answer_json':{'correct_option_id':'a'}})
    exam = {'title':'QA assigned exam','start_time':'{{flowStart}}','end_time':'{{flowEnd}}','duration_minutes':30,
            'require_camera':False,'require_mic':False,'require_fullscreen':False,'allow_review':True,
            'extra_settings_json':{'show_answers':True}}
    step('Create open exam','post','/exams','teacher',store_id('flowExam'),exam)
    groups[group][-1]['event'].insert(0, {'listen':'prerequest','script':{'type':'text/javascript','exec':[
        "pm.collectionVariables.set('flowStart', new Date(Date.now()-60000).toISOString());",
        "pm.collectionVariables.set('flowEnd', new Date(Date.now()+3600000).toISOString());"]}})
    step('Attach essay','post','/exams/{{flowExam}}/questions','teacher',
         ["pm.expect(pm.response.json().data.question_id).to.equal(pm.collectionVariables.get('flowQuestion'));"],
         {'question_id':'{{flowQuestion}}','points':2,'order_index':0})
    step('Attach choice question','post','/exams/{{flowExam}}/questions','teacher',
         ["pm.expect(pm.response.json().data.question_id).to.equal(pm.collectionVariables.get('flowChoice'));"],
         {'question_id':'{{flowChoice}}','points':1,'order_index':1})
    step('Assign to class','post','/exam-assignments?exam_id={{flowExam}}','teacher',store_id('flowAssignment'),
         {'class_id':'{{flowClass}}'})
    step('Publish exam','patch','/exams/{{flowExam}}','teacher',
         ["pm.expect(pm.response.json().data.status).to.equal('published');"],{'status':'published'})
    step('Student opens attempt through compatibility URL','post','/attempts/start','student',store_id('flowAttempt'),
         {'exam_id':'{{flowExam}}'})
    step('Read assigned question','get','/attempts/{{flowAttempt}}/questions','student',
         ["pm.expect(pm.response.json().data.map(row=>row.id)).to.include(pm.collectionVariables.get('flowQuestion'));"])
    step('Save essay','put','/attempts/{{flowAttempt}}/answers','student',store_id('flowAnswer'),
         {'question_id':'{{flowQuestion}}','answer_content':{'text':'QA Latency measures response delay.'}})
    step('Start proctoring on own attempt','post','/proctoring/sessions/{{flowAttempt}}','student',
         ["pm.expect(pm.response.json().data.attempt_id).to.equal(pm.collectionVariables.get('flowAttempt'));"])
    step('Upload synthetic video','post','/proctoring/sessions/{{flowAttempt}}/recording','student',
         ["pm.expect(pm.response.json().data.size_bytes).to.equal(Number(pm.environment.get('videoBytes')));",
          "pm.expect(pm.response.json().data.recording_url).to.equal('/uploads/recordings/'+pm.collectionVariables.get('flowAttempt')+'.webm');"])
    groups[group][-1]['request']['body']={'mode':'formdata','formdata':[{'key':'recording','type':'file','src':'qa.webm','contentType':'video/webm'}]}
    step('Submit attempt','post','/attempts/{{flowAttempt}}/submit','student',
         ["pm.expect(pm.response.json().data.status).to.equal('submitted');"])
    step('Teacher grades essay using compatibility URL','put','/answers/{{flowAnswer}}/grade','teacher',
         ["pm.expect(pm.response.json().data).to.be.an('object');"],{'points_awarded':1.5})
    for role in ('teacher','student'):
        step(role+' reloads the saved grade','get','/attempts/{{flowAttempt}}/result',role,
             ["pm.expect(Number(pm.response.json().data.score)).to.equal(1.5);",
              "pm.expect(Number(pm.response.json().data.max_score)).to.equal(3);"])
    step('Start practice from unanswered released question','post','/learning/practice','student',store_id('practice'),
         {'topic':'QA-{{flowBank}}','count':1})
    step('Read own practice before answering','get','/learning/practice/{{practice}}','student',
         ["const q=pm.response.json().data.questions[0]; pm.expect(q.question_id).to.equal(pm.collectionVariables.get('flowChoice'));",
          "pm.expect(q).not.to.have.property('correct_answer');"])
    step('Submit correct practice answer','post','/learning/practice/{{practice}}/submit','student',
         ["pm.expect(pm.response.json().data.correct_count).to.equal(1);"],
         {'answers':[{'question_id':'{{flowChoice}}','selected':['a']}]})
    step('Conflict prevents deleting an exam with submissions','delete','/exams/{{flowExam}}','teacher',
         ["pm.expect(pm.response.json().error.code).to.equal('EXAM_HAS_ATTEMPTS');"],status=409)
    step('Withdraw assignment','delete','/exam-assignments/{{flowAssignment}}','teacher',
         ["pm.expect(pm.response.json().data.deleted).to.be.true;"])
    step('Remove enrollment','delete','/classes/{{flowClass}}/enrollments/{{studentId}}','teacher',
         ["pm.expect(pm.response.json().data.deleted).to.be.true;"])
    step('Student access ends after removal','get','/classes/{{flowClass}}','student',[],status=404)
    step('Remove disposable class','delete','/classes/{{flowClass}}','teacher',
         ["pm.expect(pm.response.json().data.deleted).to.be.true;"])
    step('Create a separate unused draft','post','/exams','teacher',store_id('emptyDraft'),exam)
    step('Archive unused draft','delete','/exams/{{emptyDraft}}','teacher',
         ["pm.expect(pm.response.json().data.deleted).to.be.true;"])


def account_workflow():
    group = 'QA account lifecycle'
    case(group,'Admin creates disposable user','post','/api/v1/users',200,[
        "const u=pm.response.json().data; pm.expect(u.role).to.equal('student');",
        "pm.collectionVariables.set('newUserId',u.id); pm.collectionVariables.set('newEmail',u.email);"],
        {'full_name':'QA Example','email':'qa-{{$guid}}@example.com','password':'{{qaPassword}}','role':'student'},'admin')
    user='/api/v1/users/{{newUserId}}'
    case(group,'Replace profile','put',user,200,["pm.expect(pm.response.json().data.full_name).to.equal('QA Updated');"],
         {'full_name':'QA Updated'},'admin')
    case(group,'Confirm profile persistence','get',user,200,["pm.expect(pm.response.json().data.full_name).to.equal('QA Updated');"],role='admin')
    case(group,'Admin resets test password','post',user+'/reset-password',200,
         ["pm.expect(pm.response.json().data.id).to.equal(pm.collectionVariables.get('newUserId'));"],
         {'password':'{{qaPassword}}A'},'admin')
    case(group,'Request QA password recovery','post','/api/v1/auth/forgot-password',200,
         ["pm.expect(pm.response.json().reset_token).to.be.a('string');",
          "pm.collectionVariables.set('recoveryToken',pm.response.json().reset_token);"],{'email':'{{newEmail}}'})
    case(group,'Complete password recovery','post','/api/v1/auth/reset-password',200,
         ["pm.expect(pm.response.json().message).to.include('reset');"],{'token':'{{recoveryToken}}','password':'{{qaPassword}}B'})
    case(group,'Log in with recovered credentials','post','/api/v1/auth/login',200,
         ["pm.expect(pm.response.json().user.id).to.equal(pm.collectionVariables.get('newUserId'));",
          "pm.collectionVariables.set('newUserToken',pm.response.json().access_token);"],
         {'email':'{{newEmail}}','password':'{{qaPassword}}B'})
    case(group,'Disposable student clears own identity','delete','/api/v1/identity',200,
         ["pm.expect(pm.response.json().data.deleted).to.be.true;"],role='newUser')
    case(group,'Student cancels classroom admission','delete','/api/v1/live-classes/{{liveId}}/admission',200,
         ["pm.expect(pm.response.json().data.cancelled).to.be.true;"],role='student')
    for route in ('enroll','check'):
        case('Retired interfaces','Retired student identity '+route,'post','/api/v1/identity/'+route,410,
             ["pm.expect(pm.response.json().error.code).to.equal('LEGACY_IDENTITY_DEPRECATED');"],role='student')
    case('Retired interfaces','Browser event submission requires trusted channel','post',
         '/api/v1/proctoring/detection-events',403,
         ["pm.expect(pm.response.json().error.code).to.equal('TRUSTED_CHANNEL_REQUIRED');"],role='student')
    case(group,'Deactivate disposable user','delete',user,200,["pm.expect(pm.response.json().data.is_active).to.be.false;"],role='admin')


def generate():
    with urlopen(API + '/openapi.json', timeout=15) as response:
        paths = json.load(response)['paths']
    aliases = [('post', '/api/v1/attempts/start'), ('post', '/api/v1/attempts/{attempt_id}/answers'),
               ('put', '/api/v1/answers/{answer_id}/grade')]
    for method, path in aliases:
        paths.setdefault(path, {}).setdefault(method, {'tags': ['compatibility']})
    public = {'/health': (200, ["pm.expect(pm.response.json().data).to.deep.equal({status:'ok',database:'ok'});"]),
              '/config/webrtc': (200, ["pm.expect(pm.response.json().data.ice_servers).to.be.an('array');"]),
              '/auth/logout': (200, ['pm.expect(pm.response.json().logged_out).to.equal(true);']),
              '/auth/login': (422, []), '/auth/register': (422, []), '/auth/forgot-password': (422, []),
              '/auth/reset-password': (422, []), '/proctoring/events': (401, []),
              '/proctoring/modules/{provider}/heartbeat': (401, []), '/live-classes/provider-webhook': (401, []),
              '/recordings/{recording_id}/media': (422, [])}
    for path, methods in paths.items():
        for method, op in methods.items():
            if method not in ('get', 'post', 'put', 'patch', 'delete'):
                continue
            route = path.removeprefix('/api/v1')
            expected, checks = public.get(route, (401, []))
            concrete = re.sub(r'\{[^}]+\}', '00000000-0000-4000-8000-000000000001', path)
            case('Contract / ' + next(iter(op.get('tags', [])), 'system'), method.upper() + ' ' + path,
                 method, concrete, expected, checks, {} if op.get('requestBody') else None)
    for role in ('student', 'teacher', 'admin'):
        case('Authenticated workflows', 'Login ' + role, 'post', '/api/v1/auth/login', 200,
             ["const data = pm.response.json();", f"pm.expect(data.user.role).to.equal('{role}');",
              f"pm.collectionVariables.set('{role}Token', data.access_token);"],
             {'email': 'demo-' + role + '@example.com', 'password': '{{qaPassword}}'})
        case('Authenticated workflows', 'Read own ' + role + ' profile', 'get', '/api/v1/auth/me', 200,
             [f"pm.expect(pm.response.json().user.email).to.equal('demo-{role}@example.com');"], role=role)
    case('Data validation', 'Health route method contract', 'put', '/api/v1/health', 405,
         ["pm.expect(pm.response.headers.get('Allow')).to.include('GET');"])
    checks = ["pm.expect(pm.response.json().data).to.be.an('array');"]
    for role, routes in {
        'student': ['/classes', '/exams', '/attempts/mine', '/learning/notebook', '/learning/reviews',
                    '/notifications', '/live-classes'],
        'teacher': ['/classes', '/question-banks', '/exams', '/learning/reviews', '/live-classes'],
        'admin': ['/users', '/audit-logs', '/admin/student-cards', '/admin/ai-support/articles'],
    }.items():
        for route in routes:
            shape = checks
            if route == '/admin/ai-support/articles':
                shape = ["const data = pm.response.json().data;", "pm.expect(data.articles).to.be.an('array');",
                         "pm.expect(data.categories).to.have.keys('student','teacher');",
                         "pm.expect(data.routes).to.have.keys('student','teacher');"]
            case('Read by role', role + ' ' + route, 'get', '/api/v1' + route, 200, shape, role=role)
    # The IDs belong to the documented three-role QA seed. Assert persisted identity/content.
    for role, route, expression in [
        ('student','/classes/{{classId}}',"data.id === pm.environment.get('classId')"),
        ('student','/classes/{{classId}}/live-classes',"data.some(row => row.id === pm.environment.get('liveId'))"),
        ('student','/live-classes/{{liveId}}',"data.id === pm.environment.get('liveId')"),
        ('student','/attempts/{{attemptId}}/result',"Number(data.score) === 3.5 && Number(data.max_score) === 4"),
        ('teacher','/attempts/{{attemptId}}/result',"Number(data.score) === 3.5 && Number(data.max_score) === 4"),
        ('teacher','/question-banks/{{bankId}}',"data.name === 'DEMO - HTTP and Web'"),
        ('teacher','/question-banks/{{bankId}}/questions',"data.some(row => row.type === 'essay')"),
        ('teacher','/exams/{{examId}}',"data.title === 'DEMO - Completed example'"),
        ('teacher','/proctoring/exams/{{examId}}/report',"data.exam_id === pm.environment.get('examId')"),
        ('student','/identity/status',"typeof data.enrolled === 'boolean'"),
        ('student','/identity/exams/{{examId}}/status',"typeof data.verified === 'boolean' && ['verified','not_verified'].includes(data.status)"),
        ('student','/settings/me',"typeof data.theme === 'string'"),
        ('teacher','/chat/conversations/{{conversationId}}',"data.id === pm.environment.get('conversationId')"),
        ('admin','/chat/conversations/{{conversationId}}',"data.id === pm.environment.get('conversationId')"),
        ('admin','/users/{{studentId}}',"data.email === 'demo-student@example.com'"),
        ('admin','/admin/settings',"typeof data.support_text === 'string'"),
    ]:
        case('Seeded business records', role + ' ' + route, 'get', '/api/v1' + route, 200,
             ['const data = pm.response.json().data;', 'pm.expect(' + expression + ').to.be.true;'], role=role)
    for role in ('student', 'teacher'):
        case('Role boundaries', role + ' admin settings', 'get', '/api/v1/admin/settings', 403, role=role)
    case('Role boundaries', 'Student cannot read teacher support case', 'get',
         '/api/v1/chat/conversations/{{conversationId}}', 404, role='student')
    case('Data validation', 'Invalid user UUID', 'get', '/api/v1/users/invalid', 422, role='admin')
    case('Data validation', 'Question bank requires a name', 'post', '/api/v1/question-banks', 422, body={}, role='teacher')
    group = 'Question bank CRUD'
    route = '/api/v1/question-banks'
    resource = route + '/{{createdBank}}'
    case(group, 'Create', 'post', route, 200, ["const bank=pm.response.json().data;",
         "pm.expect(bank.name).to.equal('QA Newman');", "pm.collectionVariables.set('createdBank', bank.id);"],
         {'name': 'QA Newman'}, 'teacher')
    for name, method, label, payload in [('Read', 'get', 'QA Newman', None),
                                          ('Update', 'patch', 'QA Renamed', {'name': 'QA Renamed'}),
                                          ('Read updated value', 'get', 'QA Renamed', None)]:
        case(group, name, method, resource, 200, [f"pm.expect(pm.response.json().data.name).to.equal('{label}');"],
             payload, 'teacher')
    case(group, 'Delete', 'delete', resource, 200, ["pm.expect(pm.response.json().data.deleted).to.equal(true);"], role='teacher')
    case(group, 'Read deleted bank', 'get', resource, 404, role='teacher')
    for role,route,check in [
        ('teacher','/dashboard/stats',"pm.expect(pm.response.json().data).to.have.property('active_attempts');"),
        ('admin','/admin/ai-support/retrieval-debug/recent',"pm.expect(pm.response.json().data).to.be.an('array');"),
        ('admin','/admin/student-cards/{{studentId}}/history',"pm.expect(pm.response.json().data).to.be.an('array');"),
        ('teacher','/live-classes/{{liveId}}/recordings',"pm.expect(pm.response.json().data.recordings).to.be.an('array');"),
        ('teacher','/reports/exams/{{examId}}',"pm.expect(pm.response.json().data.statistics).to.be.an('object');"),
        ('student','/violations/{{attemptId}}',"pm.expect(pm.response.json().data).to.be.an('array');")]:
        case('Read by role',role+' '+route,'get','/api/v1'+route,200,[check],role=role)
    case('Read by role','Admin verifies retrieval diagnostics','post','/api/v1/admin/ai-support/retrieval-debug',200,
         ["pm.expect(pm.response.json().data.provider_called).to.be.false;",
          "pm.expect(pm.response.json().data.ranked).to.be.an('array');"],
         {'role':'student','query':'Xem điểm thi'},'admin')
    account_workflow()
    examination_workflow()
    group='Publish an isolated synthetic class recording'
    route='/api/v1/recordings/{{recordingId}}'
    case(group,'Teacher reads ready recording','get',route,200,["pm.expect(pm.response.json().data.status).to.equal('READY');"],role='teacher')
    case(group,'Student cannot see unpublished recording','get',route,404,role='student')
    case(group,'Publish recorded fixture','post',route+'/publish',200,["pm.expect(pm.response.json().data.status).to.equal('PUBLISHED');"],role='teacher')
    case(group,'Student sees published recording','get',route,200,["pm.expect(pm.response.json().data.id).to.equal(pm.environment.get('recordingId'));"],role='student')
    case(group,'Student gets own playback ticket','get',route+'/playback',200,[
        "pm.expect(pm.response.json().data.media_path).to.include(pm.environment.get('recordingId')+'/media?ticket=');",
        "pm.collectionVariables.set('mediaTicket',pm.response.json().data.media_path.split('?ticket=')[1]);"],role='student')
    case(group,'Stream the generated MP4','get',route+'/media?ticket={{mediaTicket}}',200,[
        "pm.expect(pm.response.headers.get('Content-Type')).to.include('video/mp4');",
        "pm.expect(Number(pm.response.headers.get('Content-Length'))).to.equal(Number(pm.environment.get('mp4Bytes')));"])
    case(group,'Withdraw recording','post',route+'/unpublish',200,["pm.expect(pm.response.json().data.status).to.equal('UNPUBLISHED');"],role='teacher')
    case(group,'Teacher removes synthetic recording','delete',route,200,role='teacher')
    case(group,'Removed recording is absent','get',route,404,role='teacher')
    save(COLLECTION, {'info': {'name': 'AI PROCTO QA', 'schema':'https://schema.getpostman.com/json/collection/v2.1.0/collection.json'},
         'item': [{'name': key, 'item': value} for key, value in groups.items()]})
    fields = ['classId','liveId','attemptId','bankId','examId','conversationId','studentId','videoBytes','recordingId','mp4Bytes']
    save(ENV, {'name': 'Local QA', 'values': [{'key': 'baseUrl', 'value': API, 'enabled': True},
         {'key': 'qaPassword', 'value': '', 'type':'secret', 'enabled':True},
         *[{'key': k,'value':'','enabled':True} for k in fields]], '_postman_variable_scope':'environment'})


def media_fixture(demo):
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4
    import imageio_ffmpeg
    from sqlalchemy import create_engine, text
    directory=RUN/'newman-media'
    directory.mkdir(exist_ok=True)
    for filename,codec in [('qa.webm','libvpx'),('qa.mp4','libx264')]:
        if not (directory/filename).exists():
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-v','error','-f','lavfi','-i',
                            'color=c=teal:s=64x48:r=1:d=1','-c:v',codec,str(directory/filename)],check=True)
    identifier=str(uuid4())
    storage=BACK/'private/recordings'
    storage.mkdir(parents=True,exist_ok=True)
    media=storage/(identifier+'.mp4')
    shutil.copyfile(directory/'qa.mp4',media)
    db=create_engine(environment()['DATABASE_URL'])
    try:
        with db.begin() as connection:
            connection.execute(text("""INSERT INTO class_recordings
                (id,live_class_id,started_by,status,storage_key,duration_seconds,file_size_bytes,access_version,delete_pending,expires_at)
                VALUES (:id,:live,:teacher,'READY',:key,1,:size,1,false,:expiry)"""),
                dict(id=identifier,live=demo['live_class_id'],teacher=demo['actors']['teacher']['id'],key=media.name,
                     size=media.stat().st_size,expiry=datetime.now(timezone.utc)+timedelta(days=1)))
    finally:
        db.dispose()
    return dict(recordingId=identifier,videoBytes=(directory/'qa.webm').stat().st_size,mp4Bytes=media.stat().st_size)


def execute():
    demo = json.loads((BACK / 'private/release-qa/demo-accounts.json').read_text())
    env = json.loads(ENV.read_text())
    env['values'][1]['value'] = demo['actors']['student']['password']
    ids = dict(classId=demo['class_id'], liveId=demo['live_class_id'], attemptId=demo['completed_attempt_id'],
               bankId=demo['bank_id'], examId=demo['exams']['Completed example'],
               conversationId=demo['conversation_id'], studentId=demo['actors']['student']['id'], **media_fixture(demo))
    for var in env['values'][2:]:
        var['value'] = ids[var['key']]
    private = RUN / 'newman-private-env.json'
    report = RUN / 'newman-private-transcript.json'
    save(private, env)
    try:
        status = subprocess.call([shutil.which('newman.cmd'), 'run', str(COLLECTION), '-e', str(private),'--working-dir',str(RUN/'newman-media'),
            '--ignore-redirects', '--timeout-request', '15000', '-r', 'cli,junit,json',
            '--reporter-junit-export', str(RUN / 'newman.xml'), '--reporter-json-export',str(report)])
        if report.exists():
            sanitized = []
            for item in json.loads(report.read_text(encoding='utf-8'))['run']['executions']:
                request = item['request']
                sanitized.append(dict(name=item['item']['name'], method=request['method'],
                    path='/'+'/'.join(request['url']['path']), status=(item.get('response') or {}).get('code')))
            save(RUN/'newman-requests.json',sanitized)
        return status
    finally:
        private.unlink(missing_ok=True)
        report.unlink(missing_ok=True)


if __name__ == '__main__':
    generate()
    sys.exit(execute())

"""Loopback-only API load after entry. No cameras or client inference are simulated here.
Run after performance/load.py has provisioned the 100 throwaway QA accounts.
"""
import asyncio
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
from uuid import uuid4

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime import BACK, RUN, environment

PORT = 18087
COUNT = 100


def seed():
    from sqlalchemy import select
    from app.core.database import SessionLocal
    from app.core.security import create_access_token
    from app.models.entities import (Exam, ExamAssignment, ExamAttempt, ExamQuestion, ExamStatus,
                                     AttemptStatus, User, UserRole, Question, QuestionType)
    with SessionLocal() as db:
        url = db.get_bind().url
        if url.host not in ('localhost', '127.0.0.1', '::1') or not url.database.startswith('ai_procto_release_qa_'):
            raise RuntimeError('Disposable database required')
        teacher = db.scalar(select(User).filter_by(role=UserRole.teacher))
        q = db.scalar(select(Question).filter_by(type=QuestionType.mcq_single))
        now = datetime.now(timezone.utc)
        exam = Exam(id=uuid4(), title='QA - concurrent submissions', created_by=teacher.id,
                    start_time=now-timedelta(minutes=5), end_time=now+timedelta(hours=2),
                    duration_minutes=60, status=ExamStatus.ongoing, require_camera=True,
                    require_mic=False, max_attempts=1, extra_settings_json={'show_answers': False})
        db.add(exam)
        db.flush()
        db.add(ExamQuestion(exam_id=exam.id, question_id=q.id, order_index=1, points=1))
        actors = []
        for n in range(COUNT):
            user = db.scalar(select(User).filter_by(email=f'qa-load-{n}@example.com', role=UserRole.student))
            aid = uuid4()
            db.add(ExamAssignment(id=uuid4(), exam_id=exam.id, student_id=user.id))
            db.add(ExamAttempt(id=aid, exam_id=exam.id, student_id=user.id, attempt_number=1,
                               status=AttemptStatus.in_progress, started_at=now, max_score=1, violation_count=0,
                               server_deadline_at=now+timedelta(hours=1)))
            actors.append((str(aid), create_access_token(str(user.id), 'student')))
        db.commit()
        return actors, str(q.id), exam.id


async def exercise():
    actors, qid, eid = seed()
    summary = {}
    async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{PORT}/api/v1/', timeout=15,
                                trust_env=False, limits=httpx.Limits(max_connections=COUNT, max_keepalive_connections=COUNT)) as client:
        for _ in range(90):
            try:
                if (await client.get('health')).json()['data']['database']=='ok':
                    break
            except httpx.HTTPError:
                await asyncio.sleep(.3)
        else:
            raise RuntimeError('API not ready')

        async def wave(name, method, path, check, **kwargs):
            async def one(aid, token):
                start = time.perf_counter()
                try:
                    r = await client.request(method, path.format(aid), headers={'Authorization':'Bearer '+token}, **kwargs)
                    result = 'ok' if r.is_success and check(r.json()['data'],aid) else 'invalid '+str(r.status_code)
                except Exception as exc:
                    result = type(exc).__name__
                return result, round((time.perf_counter()-start)*1000)
            rows = await asyncio.gather(*(one(*a) for a in actors))
            counts = Counter(r for r,_ in rows)
            summary[name] = dict(results=dict(counts), p95_ms=sorted(t for _,t in rows)[94])
            print(name, summary[name], flush=True)
            (RUN/'attempt-waves.json').write_text(json.dumps(summary, indent=2))
            if counts['ok'] != COUNT:
                raise RuntimeError('Failed wave: '+name)
        await wave('session','POST','proctoring/sessions/{}',lambda d,a: d['camera_enabled'] and d['attempt_id']==a)
        await wave('capabilities','GET','proctoring/sessions/{}/input-capabilities',
                   lambda d,a: d['client_screening']=={'objects':True,'gaze':True,'version':1})
        await wave('warnings','GET','proctoring/sessions/{}/warnings',lambda d,a:d==[])
        await wave('save','PUT','attempts/{}/answers',lambda d,a:d['attempt_id']==a and d['answer_content']=='A',
                   json={'question_id':qid,'answer_content':'A'})
        await wave('submit','POST','attempts/{}/submit',lambda d,a:d['id']==a and d['status']=='submitted')
    from app.core.database import SessionLocal
    from app.models.entities import ExamAttempt, Answer, AttemptStatus
    with SessionLocal() as db:
        rows=db.query(ExamAttempt).join(Answer).filter(ExamAttempt.exam_id==eid,
            ExamAttempt.status==AttemptStatus.submitted).with_entities(ExamAttempt.id,Answer.answer_content).all()
        if len(rows)!=COUNT or any(answer!='A' for _,answer in rows): raise RuntimeError('Missing persisted answers')
        print('Verified submissions and answers:',len(rows))


def main():
    env = environment()
    env.update(PROCTOR_MODEL_ENABLED='true', PROCTOR_CLIENT_SCREENING='true', PROCTOR_GAZE_CALIBRATION='false')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',PORT))
    with (RUN/'attempt-waves-api.log').open('w',encoding='utf8') as log:
        api = subprocess.Popen([sys.executable, '-m','uvicorn','app.main:app','--host','127.0.0.1',
                                '--port',str(PORT),'--no-access-log'],cwd=BACK,env=env,stdout=log,stderr=subprocess.STDOUT)
        try:
            subprocess.run([sys.executable,__file__,'exercise'],check=True,cwd=BACK,env=env)
        finally:
            api.terminate()
            api.wait(timeout=20)


if __name__=='__main__':
    if sys.argv[1:]==['exercise']:
        asyncio.run(exercise())
    else:
        main()

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, Header, Query, Request, WebSocket, UploadFile, File, Form, HTTPException
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import case, func, select, union, or_
from sqlalchemy.orm import Session
from app.api.deps import current_user
from app.api.responses import ok
from app.core.config import settings
from app.core.database import get_db
from app.models.entities import (AttemptStatus, DetectionEvent, ExamAttempt, ExamAssignment, ClassEnrollment,
    ProctorModelHealth, ProctoringSession, ProctorGazeBaseline, Exam, ExamStatus, AuditLog, ReviewRequest, User, UserRole)
from app.proctoring.contracts import SafeMetadata, ModelConfig, NormalizedProctorEvent, ReviewEvent
from app.services import proctor_events as domain, proctor_realtime as realtime
from app.proctoring.adapters import configured_models, runtime, AdapterContext, MonitoringFrame
from app.proctoring.diagnostics import diagnostic
from app.proctoring.baseline_store import load_baseline, freeze_baseline
from app.proctoring import entry_gaze, readiness, spot_check
from app.proctoring.local_policy import REVIEWED_OBJECTS
from app.proctoring.local_worker import GAZE_CALIBRATION_MIN_FRAMES
from app.models.entities import IdentityVerification
from app.services.exam_entry import ENTRY_TTL, entry_verification_is_current
from app.services.student_card_identity import active_reference
from app.proctoring.evidence_buffer import EvidenceFrame
from app.services import proctor_evidence
from app.services import proctor_lock

router = APIRouter()


def trusted_ingestor(x_proctor_service_key: str | None = Header(default=None)):
    if not settings.PROCTOR_INGEST_KEY or not x_proctor_service_key or not secrets.compare_digest(x_proctor_service_key, settings.PROCTOR_INGEST_KEY):
        domain.fail(401,'TRUSTED_CHANNEL_REQUIRED','A protected monitoring service credential is required.')


async def bounded_event(request):
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > 16384: domain.fail(413,'EVENT_TOO_LARGE','Monitoring event payload exceeds 16 KiB.')
    try:
        return NormalizedProctorEvent.model_validate_json(bytes(data))
    except ValidationError:
        domain.fail(422,'INVALID_PROCTOR_EVENT','Invalid normalized event. Check the event contract.')


async def persist(db, event, *, mode='model', actor_id=None):
    def save():
        try:
            result = domain.ingest(db,event,mode=mode,actor_id=actor_id)
            if mode == 'model' and result.event and not result.duplicate:
                proctor_lock.enforce(db, event.attempt_id)
            message = None
            if result.event and not result.duplicate:
                message = realtime.change(db, result.event, 'proctor_event_created' if result.created else 'proctor_event_updated',
                    notification_changed=result.notification_changed)
            db.commit()
            payload=ok({'stored':result.event is not None,'created':result.created,'duplicate':result.duplicate,'suppressed':result.suppressed,
                'event':domain.serialize(db,result.event) if result.event else None})
            return payload,message
        except Exception:
            db.rollback(); raise
    # SQLAlchemy is synchronous. A row-lock wait must never block response cleanup,
    # WebSocket delivery or another request's transaction on the asyncio loop.
    payload,message=await run_in_threadpool(save)
    await realtime.after_commit(db,message)
    return payload


@router.post('/events', dependencies=[Depends(trusted_ingestor)])
async def ingest_event(request: Request, db: Session = Depends(get_db)):
    return await persist(db,await bounded_event(request))


class SimulateEvent(BaseModel):
    model_config = ConfigDict(extra='forbid',allow_inf_nan=False)
    attempt_id: UUID
    event_type: Literal['multiple_faces','gaze_away']
    external_id: UUID = Field(default_factory=uuid4)


@router.post('/dev/simulate')
async def simulate(body: SimulateEvent, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not domain.simulator_enabled(): domain.fail(404,'NOT_FOUND','Simulator is unavailable.')
    def prepare():
        attempt = db.get(ExamAttempt,body.attempt_id)
        if not attempt: domain.fail(404,'NOT_FOUND','Attempt not found.')
        domain.exam_access(db,attempt.exam_id,user)
        return NormalizedProctorEvent(external_id=body.external_id,provider='test_simulator',exam_id=attempt.exam_id,
            attempt_id=attempt.id,student_id=attempt.student_id,source='TEST_SIMULATOR',event_type=body.event_type,
            severity='high',confidence=None,occurred_at=datetime.now(timezone.utc),message='')
    event=await run_in_threadpool(prepare)
    return await persist(db,event,mode='simulator',actor_id=user.id)


def modules(db, *, admin=False):
    result = []
    for provider,raw in settings.PROCTOR_MODELS.items():
        try: config = ModelConfig.model_validate(raw)
        except ValidationError:
            result.append({'provider':provider,'label':str(provider)[:80],'source':'OTHER','status':'UNAVAILABLE'}); continue
        enabled = settings.PROCTOR_MODEL_ENABLED and config.enabled
        calibrated = config.policies and all(policy.calibrated for policy in config.policies.values())
        health = db.get(ProctorModelHealth,provider) if enabled else None
        state = 'DISABLED' if not enabled else 'UNAVAILABLE'
        if enabled and calibrated:
            fresh = health and domain.utc(health.updated_at) >= datetime.now(timezone.utc)-timedelta(seconds=settings.PROCTOR_MODEL_HEALTH_TIMEOUT_SECONDS)
            state = health.status if fresh else readiness.idle_status(provider)
        item = {'provider':provider,'label':config.label,'source':config.source,'status':state}
        if admin: item.update(calibrated=bool(calibrated),last_seen=health.updated_at if health else None,error_code=health.error_code if health else None)
        result.append(item)
    return result


@router.get('/exams/{exam_id}/health')
def health(exam_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    domain.exam_access(db,exam_id,user)
    return ok({'modules':modules(db,admin=user.role==UserRole.admin),'simulator_enabled':domain.simulator_enabled(),
        'message':'Chưa kết nối module AI giám sát.' if not settings.PROCTOR_MODEL_ENABLED or not settings.PROCTOR_MODELS else None})


def event_scope(exam_id, simulated):
    return [DetectionEvent.exam_id==exam_id,DetectionEvent.is_simulated==simulated]


def operational_summary(db, exam, simulated=False):
    scope = event_scope(exam.id,simulated)
    rows = db.execute(select(DetectionEvent.status,DetectionEvent.severity,func.count()).where(*scope)
        .group_by(DetectionEvent.status,DetectionEvent.severity)).all()
    counts = {'total':0,'new':0,'reviewed':0,'dismissed':0,'confirmed':0,'high_priority':0}
    for status,severity,count in rows:
        counts['total']+=count; counts[status.lower()]+=count
        if severity.value in ('high','critical'): counts['high_priority']+=count
    assigned = select(ExamAssignment.student_id.label('student_id')).where(ExamAssignment.exam_id==exam.id,ExamAssignment.student_id.is_not(None))
    enrolled = select(ClassEnrollment.student_id).join(ExamAssignment,ExamAssignment.class_id==ClassEnrollment.class_id).where(ExamAssignment.exam_id==exam.id)
    attempted = select(ExamAttempt.student_id).where(ExamAttempt.exam_id==exam.id)
    roster = union(assigned,enrolled,attempted).subquery()
    latest = select(ExamAttempt.student_id,func.max(ExamAttempt.attempt_number).label('number')).where(ExamAttempt.exam_id==exam.id).group_by(ExamAttempt.student_id).subquery()
    current = select(ExamAttempt).join(latest,(latest.c.student_id==ExamAttempt.student_id)&(latest.c.number==ExamAttempt.attempt_number)).where(ExamAttempt.exam_id==exam.id)
    active = db.scalar(select(func.count()).select_from(current.where(ExamAttempt.status==AttemptStatus.in_progress,ExamAttempt.server_deadline_at>=datetime.now(timezone.utc)).subquery())) or 0
    if exam.status not in (ExamStatus.published,ExamStatus.ongoing) or not (domain.utc(exam.start_time)<=datetime.now(timezone.utc)<=domain.utc(exam.end_time)):
        active=0
    submitted = db.scalar(select(func.count()).select_from(current.where(ExamAttempt.status.in_([AttemptStatus.submitted,AttemptStatus.auto_submitted,AttemptStatus.terminated])).subquery())) or 0
    return {**counts,'total_students':db.scalar(select(func.count()).select_from(roster)) or 0,'taking':active,'submitted':submitted}


@router.get('/exams/{exam_id}/events')
def list_events(exam_id: UUID, status: Literal['NEW','REVIEWED','DISMISSED','CONFIRMED'] | None = None,
    priority: bool = False, event_type: str | None = None, attempt_id: UUID | None = None, q: str = Query('',max_length=120),
    simulated: bool = False, page: int = Query(1,ge=1), limit: int = Query(30,ge=1,le=100),
    order: Literal['newest','oldest'] = 'newest', db: Session = Depends(get_db), user: User = Depends(current_user)):
    exam = domain.exam_access(db,exam_id,user)
    query = select(DetectionEvent,User,ExamAttempt).select_from(DetectionEvent).join(ExamAttempt,ExamAttempt.id==DetectionEvent.attempt_id).join(User,User.id==ExamAttempt.student_id).where(*event_scope(exam_id,simulated))
    if status: query=query.where(DetectionEvent.status==status)
    if priority: query=query.where(DetectionEvent.severity.in_(['high','critical']))
    if event_type: query=query.where(DetectionEvent.event_type==event_type)
    if attempt_id: query=query.where(DetectionEvent.attempt_id==attempt_id)
    if q:
        term='%' + q.replace('\\','\\\\').replace('%','\\%').replace('_','\\_') + '%'
        query=query.where(or_(User.full_name.ilike(term,escape='\\'),User.student_code.ilike(term,escape='\\')))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    query = query.order_by(DetectionEvent.last_seen.desc() if order=='newest' else DetectionEvent.last_seen.asc(),DetectionEvent.id)
    rows = db.execute(query.offset((page-1)*limit).limit(limit)).all()
    # Totals cover the complete attempt/type history, not just this page or
    # the 15-second aggregation window. No double-counted browser mirrors.
    attempt_ids = {row.attempt_id for row, _, _ in rows}
    type_totals = {}
    if attempt_ids:
        type_totals = {(attempt, kind): int(count) for attempt, kind, count in db.execute(
            select(DetectionEvent.attempt_id, DetectionEvent.event_type, func.sum(DetectionEvent.occurrence_count))
            .where(DetectionEvent.attempt_id.in_(attempt_ids), DetectionEvent.is_simulated == simulated,
                   DetectionEvent.provider != 'browser_signals')
            .group_by(DetectionEvent.attempt_id, DetectionEvent.event_type))}
    types=db.scalars(select(DetectionEvent.event_type).where(*event_scope(exam_id,simulated)).distinct().order_by(DetectionEvent.event_type).limit(128)).all()
    return {'data':[{**domain.serialize(db,row,attempt=attempt,student=student),
        'type_occurrence_count':type_totals.get((row.attempt_id, row.event_type), row.occurrence_count)}
        for row,student,attempt in rows], 'meta':{'total':total,'page':page,'limit':limit,
        'event_types':types,
        'lock_reasons':proctor_lock.lock_reasons(db, exam_id, attempt_id) if attempt_id and not simulated else None,
        'summary':operational_summary(db,exam,simulated),'exam':{'id':exam.id,'title':exam.title,'status':exam.status,'start_time':exam.start_time,'end_time':exam.end_time}}}


@router.get('/events/{event_id}')
def event_detail(event_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    row = domain.event_access(db,event_id,user)
    exam=db.get(Exam,db.get(ExamAttempt,row.attempt_id).exam_id)
    return ok({**domain.serialize(db,row),'exam':{'id':exam.id,'title':exam.title},'history':domain.review_history(db,row),
        'attempt_lock':proctor_lock.lock_info(db,db.get(ExamAttempt,row.attempt_id))})


@router.get('/events/{event_id}/evidence')
def event_evidence(event_id: UUID, sample_id: str | None = Query(default=None, pattern=r'^[0-9a-f]{32}$'), db: Session = Depends(get_db), user: User = Depends(current_user)):
    import re
    row=domain.event_access(db,event_id,user)
    from app.api.media import file_at
    samples = proctor_evidence.live_samples(row.evidence_json)
    selected = next((item for item in samples if sample_id is None or item['id'] == sample_id), None)
    if selected:
        return file_at(settings.PROCTOR_EVIDENCE_ROOT, selected['id']+'.jpg', 'image/jpeg')
    if sample_id is not None:
        domain.fail(404,'EVIDENCE_NOT_FOUND','No stored snapshot is available.')
    match=re.fullmatch(r'/uploads/([0-9a-f]{32}\.(jpg|png|webp))',row.snapshot_url or '') if row.source=='LEGACY' else None
    if not match: domain.fail(404,'EVIDENCE_NOT_FOUND','No stored snapshot is available.')
    from app.services.snapshots import UPLOAD_DIR
    return file_at(UPLOAD_DIR,match.group(1),{'jpg':'image/jpeg','png':'image/png','webp':'image/webp'}[match.group(2)])


@router.patch('/events/{event_id}/review')
async def review_event(event_id: UUID, payload: ReviewEvent, db: Session = Depends(get_db), user: User = Depends(current_user)):
    def save():
        try:
            row,changed = domain.review(db,event_id,user,payload)
            if changed and not row.is_simulated:
                proctor_lock.enforce(db, row.attempt_id)
            message = realtime.change(db,row,'proctor_event_reviewed') if changed else None
            db.commit()
            exam=db.get(Exam,db.get(ExamAttempt,row.attempt_id).exam_id)
            return ok({**domain.serialize(db,row),'exam':{'id':exam.id,'title':exam.title},'history':domain.review_history(db,row),
                'attempt_lock':proctor_lock.lock_info(db,db.get(ExamAttempt,row.attempt_id))}),message
        except Exception:
            db.rollback(); raise
    result,message=await run_in_threadpool(save)
    await realtime.after_commit(db,message)
    return result


class ReopenAttempt(BaseModel):
    model_config = ConfigDict(extra='forbid')
    note: str | None = Field(default=None, max_length=1000)


@router.post('/sessions/{attempt_id}/reopen')
async def reopen_attempt(attempt_id: UUID, payload: ReopenAttempt, db: Session = Depends(get_db), user: User = Depends(current_user)):
    def save():
        try:
            attempt = proctor_lock.reopen(db, attempt_id, user, payload.note)
            message = {'type': 'attempt_update',
                'data': {'exam_id': str(attempt.exam_id), 'attempt_id': str(attempt.id)},
                'recipients': [str(uid) for uid in domain.recipients(db, db.get(Exam, attempt.exam_id))]}
            realtime.enqueue(db, message)
            db.commit()
            return ok({'attempt_id': attempt.id, 'status': attempt.status, 'server_deadline_at': attempt.server_deadline_at}), message
        except Exception:
            db.rollback(); raise
    result, message = await run_in_threadpool(save)
    await runtime.stop(attempt_id)
    await realtime.after_commit(db, message)
    return result


@router.get('/exams/{exam_id}/report')
def event_report(exam_id: UUID, simulated: bool = False, page: int = Query(1, ge=1), limit: int = Query(30, ge=1, le=100),
    student_id: UUID | None = None,
    q: str = Query('', max_length=120), alert_filter: Literal['all','with_alerts','unresolved','new','confirmed','dismissed'] = 'all',
    severity: Literal['info','low','medium','high','critical'] | None = None,
    db: Session = Depends(get_db), user: User = Depends(current_user)):
    exam = domain.exam_access(db,exam_id,user)
    scope = event_scope(exam_id,simulated)
    types = db.execute(select(DetectionEvent.event_type,func.count()).where(*scope).group_by(DetectionEvent.event_type).order_by(func.count().desc(),DetectionEvent.event_type)).all()
    pending = db.execute(select(User.id,User.full_name,User.student_code,func.count()).join(DetectionEvent,DetectionEvent.student_id==User.id)
        .where(*scope,DetectionEvent.status.in_(['NEW','REVIEWED'])).group_by(User.id,User.full_name,User.student_code).order_by(func.count().desc(),User.full_name,User.id)).all()
    from app.services.monitoring_reports import attempt_report
    return ok({'exam_id':exam.id,'exam_title':exam.title,'is_simulated':simulated,'summary':operational_summary(db,exam,simulated),
        **attempt_report(db,exam,simulated,page=page,limit=limit,q=q,alert_filter=alert_filter,severity=severity,student_id=student_id),
        'types':[{'event_type':kind,'count':count} for kind,count in types],
        'students_requiring_review':[{'id':sid,'full_name':name,'student_code':code,'count':count} for sid,name,code,count in pending]})


@router.get('/attempts/{attempt_id}/timeline')
def timeline(attempt_id: UUID, simulated: bool = False, exam_id: UUID | None = None, page: int = Query(1, ge=1),
    review_status: Literal['NEW', 'REVIEWED', 'CONFIRMED', 'DISMISSED'] | None = None,
    db: Session = Depends(get_db), user: User = Depends(current_user)):
    attempt=db.get(ExamAttempt,attempt_id)
    if not attempt: domain.fail(404,'NOT_FOUND','Attempt not found.')
    if exam_id and attempt.exam_id != exam_id: domain.fail(404,'NOT_FOUND','Attempt does not belong to this exam.')
    exam=domain.exam_access(db,attempt.exam_id,user)
    student=db.get(User,attempt.student_id)
    query=select(DetectionEvent).where(DetectionEvent.exam_id==exam.id,DetectionEvent.attempt_id==attempt.id,DetectionEvent.is_simulated==simulated)
    total=db.scalar(select(func.count()).select_from(query.subquery())) or 0
    if review_status:
        query = query.where(DetectionEvent.status == review_status)
    rows=db.scalars(query.order_by(DetectionEvent.occurred_at.asc(),DetectionEvent.id).offset((page-1)*100).limit(100)).all()
    lock = None if simulated else proctor_lock.lock_info(db, attempt)
    entries=[]
    if not review_status and attempt.started_at: entries.append({'id':'started','kind':'started','at':attempt.started_at,'label':'Bắt đầu bài thi'})
    if not review_status and attempt.submitted_at and not (lock and lock['locked_by_policy']):
        entries.append({'id':'submitted','kind':'submitted','at':attempt.submitted_at,'label':'Nộp bài' if attempt.status!=AttemptStatus.terminated else 'Lượt thi đã kết thúc'})
    if not review_status and not simulated:
        for audit in db.scalars(select(AuditLog).where(AuditLog.entity_type == 'attempt',
                AuditLog.entity_id == attempt.id, AuditLog.action.in_(['attempt_locked', 'attempt_reopened']))):
            entries.append({'id':audit.id, 'kind':audit.action, 'at':audit.created_at,
                'label':'Tạm khóa do đủ ngưỡng cảnh báo' if audit.action == 'attempt_locked'
                else 'Giám thị đã mở lại bài thi'})
    for row in rows:
        entries.append({'id':row.id,'kind':'event','at':row.occurred_at,'label':row.message or row.event_type,'event':domain.serialize(db,row,attempt=attempt,student=student)})
    if rows and not review_status:
        history=db.execute(select(AuditLog,User.full_name).outerjoin(User,User.id==AuditLog.user_id).where(
            AuditLog.entity_type=='proctor_event',AuditLog.entity_id.in_([row.id for row in rows]),
            AuditLog.action!='proctor_event_generated').order_by(AuditLog.created_at.desc(),AuditLog.id).limit(200)).all()
        for audit,name in history:
            entries.append({'id':audit.id,'kind':'review','at':audit.created_at,'event_id':audit.entity_id,
                'status':(audit.metadata_json or {}).get('to'),'actor':name,'note':(audit.metadata_json or {}).get('note')})
    entries.sort(key=lambda item:(domain.utc(item['at']),str(item['id'])))
    summary={'total':total,'new':0,'reviewed':0,'confirmed':0,'dismissed':0,'highest_severity':None}
    priorities={'info':1,'low':2,'medium':3,'high':4,'critical':5}
    for status,severity,count in db.execute(select(DetectionEvent.status,DetectionEvent.severity,func.count()).where(
        DetectionEvent.exam_id==exam.id,DetectionEvent.attempt_id==attempt.id,DetectionEvent.is_simulated==simulated
    ).group_by(DetectionEvent.status,DetectionEvent.severity)):
        summary[status.lower()]+=count
        value=severity.value
        if priorities[value]>priorities.get(summary['highest_severity'],0):summary['highest_severity']=value
    session=db.scalar(select(ProctoringSession).where(ProctoringSession.attempt_id==attempt.id,ProctoringSession.deleted_at.is_(None)))
    from app.api.v1.proctoring import recording_parts
    recordings=[]
    if session and session.full_recording_url==f'/uploads/recordings/{attempt.id}.webm':
        for path in recording_parts(attempt.id):
            info=path.stat()
            if info.st_size>0:
                recordings.append({'url':f'/uploads/recordings/{path.name}','size_bytes':info.st_size,
                    'uploaded_at':datetime.fromtimestamp(info.st_mtime,timezone.utc)})
    recording_url=recordings[0]['url'] if recordings else None
    attempts = db.scalars(select(ExamAttempt).where(ExamAttempt.exam_id == exam.id,
        ExamAttempt.student_id == attempt.student_id).order_by(ExamAttempt.attempt_number.desc(), ExamAttempt.id)).all()
    matched = summary[review_status.lower()] if review_status else total
    return ok({'attempt_id':attempt.id,'attempt_number':attempt.attempt_number,'exam_id':exam.id,'student':{'id':student.id,'full_name':student.full_name,'student_code':student.student_code},
        'attempts':[{'id':item.id,'attempt_number':item.attempt_number,'status':item.status,
                     'started_at':item.started_at,'submitted_at':item.submitted_at} for item in attempts],
        'status':attempt.status,'started_at':attempt.started_at,'submitted_at':attempt.submitted_at,
        'attempt_lock':lock,
        'gaze_calibrated':bool(load_baseline(db,attempt.id)) if not simulated and exam.require_camera else None,
        'camera_input':spot_check.input_status(attempt.id, attempt.started_at) if not simulated and exam.require_camera
            and attempt.status==AttemptStatus.in_progress and configured_models() else None,
        'recording_url':recording_url,'recordings':recordings,'entries':entries,'total_events':total,'truncated':page*100<matched,'page':page,'summary':summary})


@router.websocket('/ws')
async def monitoring_socket(websocket: WebSocket, db: Session = Depends(get_db)):
    await realtime.socket(websocket,db)


def student_attempt(db, attempt_id, user, *, active=True):
    row = db.execute(select(ExamAttempt, Exam).join(Exam, Exam.id == ExamAttempt.exam_id)
        .where(ExamAttempt.id == attempt_id)).first()
    if user.role != UserRole.student or not row or row[0].student_id != user.id:
        domain.fail(403,'FORBIDDEN','You cannot provide input for this attempt.')
    attempt, exam = row
    now=datetime.now(timezone.utc)
    if active and (attempt.status!=AttemptStatus.in_progress or not attempt.server_deadline_at or now>domain.utc(attempt.server_deadline_at)
        or not exam or exam.deleted_at or exam.status not in (ExamStatus.published,ExamStatus.ongoing) or now<domain.utc(exam.start_time) or now>domain.utc(exam.end_time)):
        domain.fail(409,'ATTEMPT_INACTIVE','The attempt is no longer active.')
    return attempt,exam


@router.get('/sessions/{attempt_id}/input-capabilities')
def input_capabilities(attempt_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _,exam=student_attempt(db,attempt_id,user)
    models=configured_models() if exam.require_camera else []
    calibration_enabled=settings.ENVIRONMENT.lower() in {'development','dev','local'} and settings.PROCTOR_GAZE_CALIBRATION
    diagnostic('capabilities', camera_required=exam.require_camera, model_enabled=settings.PROCTOR_MODEL_ENABLED,
        providers=[provider for provider,_,_ in models])
    result={'enabled':bool(models),'frame_interval_ms':min(profile.frame_interval_ms for _,profile,_ in models) if models else None,
        'gaze_calibration_enabled':calibration_enabled}
    providers = {provider for provider, _, _ in models}
    # The browser can only propose evidence. Never accept client verdicts or
    # change the server policy, thresholds or ownership checks on /frame.
    if (settings.PROCTOR_CLIENT_SCREENING and not calibration_enabled and providers
            and providers <= {'local_gaze', 'local_yolo'}):
        result['client_screening'] = {'version': 1, 'objects': 'local_yolo' in providers,
                                      'gaze': 'local_gaze' in providers}
        # Ask for frames at random times so that a silent browser is still checked here.
        if wanted := spot_check.frames_wanted(attempt_id):
            result['spot_check_frames'] = wanted
    if any(provider == 'local_gaze' for provider, _, _ in models):
        progress = runtime.calibration_progress(attempt_id)
        if progress is None:
            ready = bool(load_baseline(db, attempt_id))
            progress = {'status': 'READY' if ready else 'COLLECTING',
                        'valid_frames': GAZE_CALIBRATION_MIN_FRAMES if ready else 0,
                        'required_frames': GAZE_CALIBRATION_MIN_FRAMES}
        result['gaze_calibration'] = progress
    if settings.PROCTOR_DIAGNOSTICS: result['diagnostics_enabled']=True
    return ok(result)


class ScreeningReminder(BaseModel):
    external_id: UUID
    kind: Literal['object_phone', 'object_book', 'object_headphone', 'object_laptop', 'object_smartwatch',
                  'person_in_background', 'face_not_detected', 'HEAD_LEFT', 'HEAD_RIGHT', 'HEAD_DOWN',
                  'GAZE_LEFT', 'GAZE_RIGHT', 'GAZE_UP', 'GAZE_DOWN', 'EYES_UNCLEAR']


SCREENING_SIGNALS = {
    'object_phone': ('object_phone', 'cell phone', 'Camera nghi có điện thoại'),
    'object_book': ('object_book', 'book', 'Camera nghi có sách'),
    'object_headphone': ('object_headphone', 'headphone', 'Camera nghi có tai nghe'),
    'object_laptop': ('object_laptop', 'laptop', 'Camera nghi có máy tính xách tay'),
    'object_smartwatch': ('object_smartwatch', 'smartwatch', 'Camera nghi có đồng hồ thông minh'),
    'person_in_background': ('person_in_background', 'multiple_people', 'Có thêm người trong khung hình'),
    'face_not_detected': ('face_not_detected', 'KHONG_THAY_MAT', 'Không phát hiện khuôn mặt'),
    'HEAD_LEFT': ('head_turned', 'QUAY_SANG_TRAI', 'Quay đầu sang trái'),
    'HEAD_RIGHT': ('head_turned', 'QUAY_SANG_PHAI', 'Quay đầu sang phải'),
    'HEAD_DOWN': ('head_turned', 'CUI_XUONG_BAN', 'Cúi đầu xuống'),
    'GAZE_LEFT': ('gaze_away', 'LIEC_SANG_TRAI', 'Liếc mắt sang trái'),
    'GAZE_RIGHT': ('gaze_away', 'LIEC_SANG_PHAI', 'Liếc mắt sang phải'),
    'GAZE_UP': ('gaze_away', 'LIEC_LEN_TREN', 'Nhìn lên trên'),
    'GAZE_DOWN': ('gaze_away', 'LIEC_XUONG_DUOI', 'Nhìn xuống dưới'),
    'EYES_UNCLEAR': ('eyes_unclear', 'EYES_UNCLEAR', 'Chưa thấy rõ mắt'),
}


@router.post('/sessions/{attempt_id}/reminders')
def record_reminder(attempt_id: UUID, body: ScreeningReminder,
                    db: Session = Depends(get_db), user: User = Depends(current_user)):
    attempt, exam = student_attempt(db, attempt_id, user)
    if not exam.require_camera:
        domain.fail(409, 'CAMERA_DISABLED', 'Camera monitoring is disabled.')
    kind, label, title = SCREENING_SIGNALS[body.kind]
    event = NormalizedProctorEvent(external_id=body.external_id, provider='client_screening',
        exam_id=exam.id, attempt_id=attempt.id, student_id=user.id,
        source='OBJECT' if kind in domain.OBJECT_SIGNALS else 'FACE', event_type=kind,
        occurred_at=datetime.now(timezone.utc), severity='low', message=title,
        metadata=SafeMetadata(label=label, incident_id=body.external_id))
    result = domain.ingest(db, event, mode='screening', actor_id=user.id, update_health=False)
    locked = proctor_lock.enforce(db, attempt.id)
    data = {'locked': locked, 'event_id': result.event.id,
            'warning_count': proctor_lock.warning_count(db, attempt.id)}
    db.commit()
    return ok(data)


@router.get('/sessions/{attempt_id}/warnings')
def student_warnings(attempt_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Owner-only feedback; evidence, confidence and teacher review notes stay private."""
    student_attempt(db, attempt_id, user)
    rows = db.execute(select(DetectionEvent, ReviewRequest.id)
        .outerjoin(ReviewRequest, ReviewRequest.event_id == DetectionEvent.id).where(
        DetectionEvent.attempt_id == attempt_id,
        DetectionEvent.is_simulated.is_(False),
        DetectionEvent.provider != 'browser_signals',
        proctor_lock.active_student_alert(),
    ).order_by(DetectionEvent.last_seen.desc(), DetectionEvent.id).limit(20)).all()
    # Dismissed occurrences must also disappear from the student's totals.
    type_totals = {kind: int(count) for kind, count in db.execute(
        select(DetectionEvent.event_type, func.sum(DetectionEvent.occurrence_count)).where(
            DetectionEvent.attempt_id == attempt_id, DetectionEvent.is_simulated.is_(False),
            DetectionEvent.provider != 'browser_signals', proctor_lock.active_student_alert())
        .group_by(DetectionEvent.event_type))}
    response = ok([{'id': str(row.id), 'event_type': row.event_type,
                'occurred_at': row.last_seen or row.occurred_at,
                'occurrence_count': row.occurrence_count, **({'reported': True} if request_id else {}),
                'type_occurrence_count': type_totals.get(row.event_type, row.occurrence_count),
                **({'suspected': True} if row.provider in ('local_yolo', 'client_screening')
                   and row.event_type in REVIEWED_OBJECTS and row.status != 'CONFIRMED' else {}),
                # The Student may see the direction of their own warning, but
                # not model confidences, evidence frames or teacher review notes.
                **({'direction_label': row.message}
                   if row.provider in ('local_gaze', 'client_screening') and row.event_type in ('gaze_away', 'head_turned', 'gaze_repeated')
                   and row.message else {})}
               for row, request_id in rows])
    # Totals include types whose most recent incident is outside the last 20 rows.
    response['meta']['type_totals'] = type_totals
    response['meta']['warning_count'] = proctor_lock.warning_count(db, attempt_id)
    return response


async def _read_camera_frame(frame: UploadFile):
    try: content=await frame.read(1024*1024+1)
    finally: await frame.close()
    if len(content)>1024*1024: domain.fail(413,'FRAME_TOO_LARGE','Frame exceeds the input limit.')
    if frame.content_type not in {'image/jpeg','image/png'}: domain.fail(415,'INVALID_FRAME','Only JPEG/PNG input is accepted.')
    try:
        from io import BytesIO
        from PIL import Image
        with Image.open(BytesIO(content)) as image:
            if image.format not in {'JPEG','PNG'} or image.width*image.height>2000000: raise ValueError('Invalid dimensions')
            image.verify()
    except Exception:
        domain.fail(422,'INVALID_FRAME','Invalid monitoring image.')
    return content


@router.post('/entry/{proof_id}/gaze/frame')
async def entry_frame(proof_id: UUID, frame: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(current_user)):
    def prepare():
        proof = db.get(IdentityVerification, proof_id)
        now = datetime.now(timezone.utc)
        if (user.role != UserRole.student or not proof or proof.student_id != user.id
                or not entry_verification_is_current(proof, active_reference(db, user), user, proof.exam_id, now)
                or not proof.liveness_json.get('prepare_gaze')):
            domain.fail(403, 'ENTRY_EXPIRED', 'Vui lòng xác minh lại khuôn mặt trước khi lấy mốc nhìn thẳng.')
        expires = datetime.fromisoformat(proof.liveness_json['frame_received_at']) + ENTRY_TTL
        db.rollback()
        return expires

    expires = await run_in_threadpool(prepare)
    content = await _read_camera_frame(frame)
    stamp = datetime.now(timezone.utc)
    remaining = (expires - stamp).total_seconds()
    if remaining <= 0:
        domain.fail(403, 'ENTRY_EXPIRED', 'Vui lòng xác minh lại khuôn mặt.')
    return ok(await entry_gaze.sample(proof_id, MonitoringFrame(content, frame.content_type, stamp), remaining))


@router.post('/sessions/{attempt_id}/frame')
async def camera_frame(attempt_id: UUID, request: Request, frame: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(current_user), preview: bool = Form(False), screened: bool = Form(False)):
    # An ephemeral correlation ID never contains an attempt/student identifier.
    try: trace=str(UUID(request.headers.get('x-proctor-trace','')))
    except ValueError: trace=str(uuid4())
    def prepare():
        attempt,exam=student_attempt(db,attempt_id,user)
        session = db.execute(select(ProctoringSession.camera_enabled, ProctorGazeBaseline.values_json)
            .outerjoin(ProctorGazeBaseline, ProctorGazeBaseline.attempt_id==ProctoringSession.attempt_id)
            .where(ProctoringSession.attempt_id==attempt.id,ProctoringSession.deleted_at.is_(None))).first()
        if not exam.require_camera or not session or not session.camera_enabled:
            domain.fail(409,'CAMERA_SESSION_REQUIRED','An existing enabled camera session is required.')
        if not configured_models(): domain.fail(503,'MODEL_DISABLED','No monitoring model is connected.')
        context=AdapterContext(attempt.exam_id,attempt.id,attempt.student_id,session.values_json)
        db.rollback()  # No transaction/connection while awaiting inference.
        return context
    try: context=await run_in_threadpool(prepare)
    except HTTPException as error:
        diagnostic('frame_rejected', trace=trace, status=error.status_code, code=error.detail.get('code') if isinstance(error.detail,dict) else None)
        raise
    content = await _read_camera_frame(frame)
    diagnostic('frame_received', trace=trace, content_type=frame.content_type, bytes=len(content))
    spot_check.frame_received(attempt_id)
    observed_at = datetime.now(timezone.utc)
    events,states=await runtime.process_frame(context,MonitoringFrame(content,frame.content_type,observed_at,trace))
    overlay = runtime.camera_preview(attempt_id, observed_at, states) if preview is True else None
    face = runtime.camera_preview(attempt_id, observed_at, states).get('face') or {}
    eyes_hidden = face.get('status') == 'eyes'
    # Copy attempt-local references before leaving the inference task. For a
    # delayed rolling alert, a neutral frame now is not evidence of earlier gaze.
    gaze_frames = runtime.gaze_evidence(attempt_id, observed_at)
    def save():
        changes=[]; created_files=[]; accepted_ids=[]
        try:
            attempt,exam=student_attempt(db,attempt_id,user)  # Recheck submit/expiry during inference.
            if context.gaze_baseline is None:
                freeze_baseline(db, attempt_id, runtime.gaze_baseline(attempt_id))
            for event in events[:32]:
                # A frame can emit events from several providers. Write health
                # once below, after all event and notification changes.
                result=domain.ingest(db,event,update_health=False,screened=screened is True)
                diagnostic('event_persistence', trace=trace, event_type=event.event_type, created=result.created,
                    duplicate=result.duplicate, suppressed=result.suppressed)
                if result.event and not result.duplicate:
                    accepted_ids.append(result.event.id)
                    if event.provider == 'local_gaze' and event.event_type == 'gaze_repeated':
                        evidence_frames = gaze_frames
                    else:
                        evidence_frames = [EvidenceFrame(content, observed_at,
                            (event.metadata.label,) if event.provider == 'local_gaze' and event.metadata.label else (),
                            tuple(event.evidence.bounding_boxes) if event.evidence else ())]
                    proctor_evidence.attach(result.event, evidence_frames, created_files)
                    changes.append(realtime.change(db, result.event, 'proctor_event_created' if result.created else 'proctor_event_updated',
                        notification_changed=result.notification_changed))
            hidden = domain.confirm_eyes_unclear(db, attempt_id, observed_at) if eyes_hidden else None
            if hidden:
                proctor_evidence.attach(hidden, [EvidenceFrame(content, observed_at, (), ())], created_files)
                changes.append(realtime.change(db, hidden, 'proctor_event_updated'))
            # Acquire shared health rows in a consistent order across attempts.
            for provider,state,code in sorted(states, key=lambda state: state[0] or ''):
                if provider and domain.touch_health(db,provider,state,code): changes.append(realtime.health_change(db,provider,exam))
            if accepted_ids:
                proctor_lock.enforce(db, attempt_id)
            # Do not expose review-only events or evidence in a frame response.
            visible = bool(accepted_ids) and db.scalar(select(DetectionEvent.id).where(
                DetectionEvent.attempt_id == attempt_id, DetectionEvent.id.in_(accepted_ids),
                DetectionEvent.is_simulated.is_(False), proctor_lock.active_student_alert()
            ).limit(1)) is not None
            db.commit()
            diagnostic('frame_committed', trace=trace, changes=len(changes))
            return changes, attempt.status.value, visible
        except Exception:
            db.rollback(); proctor_evidence.discard(created_files); raise
    try: changes, attempt_status, visible=await run_in_threadpool(save)
    except HTTPException as error:
        if error.status_code==409: await runtime.stop(attempt_id)
        raise
    for message in changes: await realtime.after_commit(db,message)
    # Preview is opt-in and contains no scores, identity, evidence or review state.
    response={'processed':not states or any(state == 'ACTIVE' for _,state,_ in states)}
    if states and all(state == 'ACTIVE' for _,state,_ in states): spot_check.frame_analysed(attempt_id)
    if visible and attempt_status == 'in_progress':
        response['warnings_changed'] = True
    if overlay is not None and attempt_status == 'in_progress':
        response['preview'] = overlay
    if attempt_status != 'in_progress':
        response['attempt_status'] = attempt_status
    progress = runtime.calibration_progress(attempt_id)
    if any(provider == 'local_gaze' and state != 'ACTIVE' for provider, state, _ in states):
        progress = {'status': 'UNAVAILABLE', 'valid_frames': 0, 'required_frames': GAZE_CALIBRATION_MIN_FRAMES}
    if progress is not None:
        response['gaze_calibration'] = progress
    diagnostic('frame_ack', trace=trace, processed=response['processed'], states=[(provider,state,code) for provider,state,code in states])
    if settings.ENVIRONMENT.lower() in {'development','dev','local'} and settings.PROCTOR_GAZE_CALIBRATION:
        response['gaze_calibration_sample']=runtime.calibration_sample(attempt_id)
    return ok(response)


@router.delete('/sessions/{attempt_id}/input')
async def stop_input(attempt_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    await run_in_threadpool(student_attempt,db,attempt_id,user,active=False)
    await runtime.stop(attempt_id)
    return ok({'stopped':True})


class ModelHeartbeat(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['ACTIVE','DEGRADED','UNAVAILABLE']
    error_code: Literal['MODEL_TIMEOUT','MODEL_UNAVAILABLE','INVALID_MODEL_OUTPUT'] | None = None


@router.post('/modules/{provider}/heartbeat', dependencies=[Depends(trusted_ingestor)])
async def heartbeat(provider: str, body: ModelHeartbeat, db: Session = Depends(get_db)):
    domain.model_config(provider)
    def save():
        try:
            message=realtime.health_change(db,provider) if domain.touch_health(db,provider,body.status,body.error_code) else None
            db.commit();return message
        except Exception:
            db.rollback();raise
    message=await run_in_threadpool(save)
    await realtime.after_commit(db,message)
    return ok({'accepted':True})

from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from time import perf_counter
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.responses import ok
from app.api.v1.chat import append_message, event_for
from app.core.config import get_settings
from app.core.database import SessionLocal, get_db
from app.models.entities import AttemptStatus, ExamAttempt, SupportConversation, SupportSession, SupportTurn, SupportMessage, User, UserRole
from app.services import support_knowledge as kb, support_realtime as realtime
from app.services import support_academic as academic
from app.services.support_calculation import calculate, is_calculation
from app.services.support_assistant_provider import (
    AcademicIntentPlan, get_support_provider, SupportProviderUnavailable, SupportProviderNotConfigured,
)
from app.services.ai_provider import AIProviderError, provider_configured, provider_status, ai_trace
from app.services.support_academic_presentation import format_academic_answer
from app.services.ai_metrics import measure, measured_stream, provider_metrics
from app.services.audit import record_audit
from app.models.entities import AIActivity

router = APIRouter(prefix='/support-assistant')
ACTIVE = ('AI_ACTIVE', 'ESCALATED', 'ADMIN_ACTIVE')
GREETING = 'Xin chào! Bạn cần hỗ trợ vấn đề nào?'
KNOWLEDGE_NOT_FOUND = 'Tôi chưa tìm thấy hướng dẫn phù hợp cho vấn đề này.'


class Start(BaseModel):
    model_config = ConfigDict(extra='forbid')
    new: bool = False
    client_id: UUID | None = None


class Command(BaseModel):
    model_config = ConfigDict(extra='forbid')
    client_id: UUID
    action: Literal['category', 'topic', 'message', 'clarify', 'retry', 'resolved', 'unresolved', 'escalate', 'close', 'reopen']
    text: str = Field(default='', max_length=2000)
    value: str = Field(default='', max_length=80)
    route: str = Field(default='', max_length=160)
    error_code: Literal['STUDENT_CODE_MISMATCH', 'FACE_TOO_SMALL', 'CAMERA_PERMISSION_DENIED'] | None = None

    @field_validator('text', 'value', 'route')
    @classmethod
    def clean(cls, value):
        if '\x00' in value:
            raise ValueError('Invalid text')
        return value.strip()


def exam_guard(db, user):
    if user.role == UserRole.student and db.scalar(select(ExamAttempt.id).where(
            ExamAttempt.student_id == user.id, ExamAttempt.status == AttemptStatus.in_progress,
            ExamAttempt.server_deadline_at > datetime.now(timezone.utc)).limit(1)):
        raise HTTPException(403, detail={'code': 'EXAM_IN_PROGRESS',
            'message': 'Hỗ trợ AI tạm khóa trong khi bạn đang làm bài thi. Hãy tiếp tục bài thi và liên hệ giám thị qua chức năng của kỳ thi.'})


def eligible(user):
    if user.role not in (UserRole.student, UserRole.teacher):
        raise HTTPException(403, 'AI support is for students and teachers')


def owned(db, user, session_id, lock=False):
    query = select(SupportSession).where(SupportSession.id == session_id)
    if user.role != UserRole.admin:
        query = query.where(SupportSession.user_id == user.id, SupportSession.role == user.role.value)
    row = db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)
    if not row or (user.role == UserRole.admin and not row.conversation_id):
        raise HTTPException(404, 'Support session not found')
    return row


def turns(db, row):
    return db.scalars(select(SupportTurn).where(SupportTurn.session_id == row.id)
                      .order_by(SupportTurn.created_at, SupportTurn.id)).all()


def snapshot(db, row):
    category = kb.category_for(row.role, row.category)
    active_articles = {a['id'] for a in kb.articles(db) if a['role'] == row.role and a['is_active']}
    topic = next((item for item in (category or {}).get('topics', []) if item['id'] == row.topic), None)
    owner = db.get(User, row.user_id)
    messages, scope_cache = [], {}
    for turn in turns(db, row):
        data_sources = [s for s in turn.sources if s.get('kind') == 'system_data']
        authorized = True
        for source in data_sources:
            key = json.dumps(source.get('scope', {}), sort_keys=True)
            if key not in scope_cache:
                scope_cache[key] = owner.role == UserRole(row.role) and owner.is_active and academic.source_still_authorized(db, owner, source)
            authorized = authorized and scope_cache[key]
        messages.append({'id': turn.id, 'user_text': turn.user_text,
            'assistant_text': turn.assistant_text if authorized else 'Dữ liệu trong câu trả lời này không còn thuộc phạm vi bạn được phép xem.',
            'action': turn.action, 'sources': turn.sources if authorized else [],
            'used_provider': turn.used_provider, 'created_at': turn.created_at})
    return {'id': row.id, 'status': row.status, 'phase': row.phase, 'category': row.category,
        'title': ' · '.join(filter(None, [(category or {}).get('label', 'Vấn đề khác'), (topic or {}).get('label')])),
        'topic': row.topic, 'created_at': row.created_at, 'updated_at': row.updated_at,
        'closed_at': row.closed_at, 'closed_by': row.closed_by,
        'provider_configured': provider_configured(),
        'provider_error': provider_status()['error'],
        'ai_error': row.summary.get('ai_error') if row.phase == 'UNAVAILABLE' else None,
        'support_error': row.summary.get('support_error') if row.phase == 'ESCALATE' else None,
        'conversation_id': row.conversation_id, 'summary': {k: v for k, v in row.summary.items() if k not in ('data_pending', 'data_retry', 'data_context', 'suggestions')}, 'greeting': GREETING,
        'suggestions': list(row.summary.get('suggestions', [])) if row.status == 'AI_ACTIVE' else [],
        'categories': [{'id': c['id'], 'label': c['label']} for c in kb.categories(row.role)],
        'topics': [{'id': t['id'], 'label': t['label']} for t in (category or {}).get('topics', []) if t['article_id'] in active_articles],
        'messages': messages}


def close_session(db, row, actor):
    """Caller holds owner -> conversation -> session locks. Never mark messages read."""
    now = datetime.now(timezone.utc)
    row.status = 'CLOSED'; row.closed_at = now; row.closed_by = actor.id; row.updated_at = now
    admin = actor.role == UserRole.admin
    if admin:
        row.resolved_at = now
    text = 'Quản trị viên đã đánh dấu yêu cầu hỗ trợ là đã giải quyết.' if admin else 'Cuộc trò chuyện đã kết thúc.'
    event = {'type': 'resync', 'session_id': str(row.id), 'recipients': [str(row.user_id)]}
    if row.conversation_id:
        conversation = db.get(SupportConversation, row.conversation_id)
        if conversation.last_message_at:
            last = conversation.last_message_at
            now = max(now, (last.replace(tzinfo=timezone.utc) if last.tzinfo is None else last) + timedelta(microseconds=1))
        db.add(SupportMessage(id=uuid4(), conversation_id=conversation.id, sender_id=actor.id, client_id=uuid4(),
            body=text, kind='system', created_at=now))
        conversation.updated_at = conversation.last_message_at = now
        event = event_for(db, conversation, 'resync')
    realtime.enqueue(db, event)
    return text, event


@router.post('/sessions')
def start(body: Start, background_tasks: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    eligible(user); exam_guard(db, user)
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    if body.client_id:
        previous = db.scalar(select(SupportSession).where(SupportSession.user_id == user.id, SupportSession.start_key == body.client_id))
        if previous:
            if previous.role != user.role.value:
                raise HTTPException(409, 'Retry key belongs to a previous account role')
            result = snapshot(db, previous); db.commit(); return ok(result)
    row = db.scalar(select(SupportSession).where(SupportSession.user_id == user.id, SupportSession.status.in_(ACTIVE))
                    .order_by(SupportSession.created_at.desc(), SupportSession.id.desc()).limit(1))
    if row and row.role == user.role.value and not body.new:
        result = snapshot(db, row); db.commit(); return ok(result)
    recent = db.scalar(select(func.count()).select_from(SupportSession).where(SupportSession.user_id == user.id,
        SupportSession.created_at > datetime.now(timezone.utc) - timedelta(days=1)))
    if recent >= 30:
        raise HTTPException(429, 'Bạn đã tạo nhiều phiên hỗ trợ hôm nay. Vui lòng quay lại phiên gần nhất.')
    event = None
    if row:
        if row.conversation_id:
            db.scalar(select(SupportConversation).where(SupportConversation.id == row.conversation_id).with_for_update())
        row = db.scalar(select(SupportSession).where(SupportSession.id == row.id, SupportSession.user_id == user.id)
                        .with_for_update().execution_options(populate_existing=True))
        _, event = close_session(db, row, user)
        db.flush()
    now = datetime.now(timezone.utc)
    row = SupportSession(id=uuid4(), user_id=user.id, role=user.role.value, status='AI_ACTIVE', phase='CATEGORY', summary={}, start_key=body.client_id, created_at=now, updated_at=now)
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        # Two browser tabs can race on first open on engines without row locks.
        # Only recover the exact retry or the owner's active session for a resume.
        db.rollback()
        winner = None
        same_owner = (SupportSession.user_id == user.id, SupportSession.role == user.role.value)
        if body.client_id:
            winner = db.scalar(select(SupportSession).where(*same_owner, SupportSession.start_key == body.client_id))
        if winner is None and not body.new:
            winner = db.scalar(select(SupportSession).where(*same_owner, SupportSession.status.in_(ACTIVE)))
        if winner is None:
            raise
        return ok(snapshot(db, winner))
    if event:
        background_tasks.add_task(realtime.after_commit, db, event)
    return ok(snapshot(db, row))


@router.get('/sessions')
def history(cursor: UUID | None = None, limit: int = Query(30, ge=1, le=100),
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    eligible(user); exam_guard(db, user)
    query = select(SupportSession).where(SupportSession.user_id == user.id, SupportSession.role == user.role.value)
    if cursor:
        anchor = owned(db, user, cursor)
        query = query.where((SupportSession.created_at < anchor.created_at) |
            ((SupportSession.created_at == anchor.created_at) & (SupportSession.id < anchor.id)))
    rows = db.scalars(query.order_by(SupportSession.created_at.desc(), SupportSession.id.desc()).limit(limit + 1)).all()
    conversation_ids = [row.conversation_id for row in rows[:limit] if row.conversation_id]
    unread = dict(db.execute(select(SupportMessage.conversation_id, func.count()).where(
        SupportMessage.conversation_id.in_(conversation_ids), SupportMessage.read_at.is_(None),
        SupportMessage.sender_id != user.id, SupportMessage.kind != 'system').group_by(SupportMessage.conversation_id)).all()) if conversation_ids else {}
    items = []
    for row in rows[:limit]:
        category = kb.category_for(row.role, row.category)
        topic = next((item for item in (category or {}).get('topics', []) if item['id'] == row.topic), None)
        items.append({'id': row.id, 'status': row.status, 'title': ' · '.join(filter(None, [(category or {}).get('label', 'Vấn đề khác'), (topic or {}).get('label')])),
            'created_at': row.created_at, 'updated_at': row.updated_at, 'closed_at': row.closed_at, 'unread_count': unread.get(row.conversation_id, 0)})
    return {'data': items, 'meta': {'next_cursor': str(rows[limit - 1].id) if len(rows) > limit else None}}


@router.get('/sessions/{session_id}')
def get_session(session_id: UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    exam_guard(db, user)
    return ok(snapshot(db, owned(db, user, session_id)))


def answer_from_articles(row, articles, *, reply='', summary='', suggestions=None):
    articles = [a for a in articles if a]
    sources = [kb.public_source(a) for a in articles]
    needs_admin = any(a['requires_admin'] for a in articles)
    if not sources:
        row.phase = 'ESCALATE'
        row.summary = {**{k: v for k, v in row.summary.items() if k != 'suggestions'},
            'support_error': {'code': 'SUPPORT_KNOWLEDGE_NOT_FOUND', 'message': KNOWLEDGE_NOT_FOUND}}
        return KNOWLEDGE_NOT_FOUND, []
    row.phase = 'ESCALATE' if needs_admin else 'FEEDBACK'
    clean_items = [item for item in (suggestions or []) if isinstance(item, str) and item.strip()][:3]
    if clean_items and not needs_admin:
        row.summary = {**row.summary, 'suggestions': clean_items}
    else:
        row.summary = {k: v for k, v in row.summary.items() if k != 'suggestions'}
    if reply and reply.strip():
        text = reply.strip()
        if needs_admin and 'quản trị viên' not in text.lower() and 'system admin' not in text.lower():
            text += '\n\nVấn đề này cần quản trị viên hệ thống kiểm tra.'
        return text, sources
    body_text = '\n\n'.join(a['title'] + '\n' + '\n'.join(f'{i + 1}. {s}' for i, s in enumerate(a['steps'])) for a in articles)
    text = (summary.strip() + '\n\n' + body_text) if summary and summary.strip() else body_text
    text += ('\n\nVấn đề này cần quản trị viên hệ thống kiểm tra.' if needs_admin
             else '\n\nBạn thử các bước trên xem vấn đề đã được giải quyết chưa.')
    return text, sources


def capabilities_overview(role):
    if role == 'teacher':
        return (
            'Mình là **ProctoOwl AI** (chạy trên nền Gemini) — trợ lý thông minh toàn diện cho giảng viên. Bạn có thể hỏi mình **bất cứ điều gì**:\n'
            '• **Hỏi đáp mọi lĩnh vực như Gemini / ChatGPT**: giải thích kiến thức chuyên môn, viết & sửa code, soạn đề cương/câu hỏi, so sánh bảng biểu, dịch thuật, tóm tắt tài liệu và viết nội dung.\n'
            '• **Tra cứu nhanh dữ liệu lớp & kỳ thi**: xem điểm sinh viên, lịch sử làm bài, danh sách chưa nộp/chưa làm, đề đang mở, thống kê điểm lớp và cảnh báo giám sát.\n'
            '• **Hướng dẫn thao tác ProctoOwl & kết nối Admin**: tạo câu hỏi từ Word/PDF bằng AI, giám sát thi, lớp trực tuyến và chuyển quản trị viên khi cần.\n\n'
            'Bạn muốn hỏi gì, cứ nhắn tự nhiên nhé!',
            ['So sánh TCP và UDP bằng bảng', 'Thống kê điểm lớp', 'Tạo câu hỏi từ Word/PDF như thế nào?'],
        )
    return (
        'Mình là **ProctoOwl AI** (chạy trên nền Gemini) — trợ lý thông minh toàn diện cho sinh viên. Bạn có thể hỏi mình **bất cứ điều gì**:\n'
        '• **Hỏi đáp học tập & mọi lĩnh vực như Gemini / ChatGPT**: giải thích bài học, hướng dẫn giải toán/lập trình kèm code mẫu, tóm tắt kiến thức, dịch tiếng Anh, lên kế hoạch ôn thi và hỏi đáp đời sống.\n'
        '• **Tra cứu nhanh kết quả cá nhân**: xem điểm các bài kiểm tra, lịch sử làm bài và các đề thi đang mở cho bạn.\n'
        '• **Hướng dẫn ProctoOwl & hỗ trợ kỹ thuật**: vào kỳ thi, xác minh khuôn mặt & thẻ sinh viên, sửa lỗi camera/micro, lớp trực tuyến và liên hệ System Admin khi cần.\n\n'
        'Bạn cần hỏi gì, cứ nhắn tự nhiên nhé!',
        ['Giải thích TCP khác UDP ở điểm nào?', 'Xem điểm của tôi', 'Bài kiểm tra nào đang mở?'],
    )


def data_followup_suggestions(role, result):
    if result.get('status') not in ('results', 'report'):
        return []
    if role == 'teacher':
        return ['Sinh viên nào chưa làm bài?', 'Bài kiểm tra nào đang mở?', 'Thống kê cảnh báo giám sát']
    return ['Lịch sử làm bài của tôi', 'Bài kiểm tra nào đang mở?']


def full_chat_history(db, row):
    """Build true multi-turn Gemini chat history (up to 12 turns), excluding private DB lookups."""
    messages = []
    for turn in turns(db, row)[-12:]:
        if turn.action not in ('message', 'topic', 'retry'):
            continue
        if any(s.get('kind') == 'system_data' for s in turn.sources):
            continue
        if turn.user_text and turn.action != 'retry':
            messages.append({'role': 'user', 'content': kb.redact(turn.user_text)[:1500]})
        if turn.assistant_text and turn.assistant_text != KNOWLEDGE_NOT_FOUND:
            messages.append({'role': 'assistant', 'content': kb.redact(turn.assistant_text)[:2000]})
    return messages


def recent_conversation_context(db, row):
    context = []
    for turn in turns(db, row)[-4:]:
        if turn.action not in ('message', 'topic', 'category', 'clarify'):
            continue
        entry = {'action': turn.action}
        if turn.user_text:
            entry['user_text'] = kb.redact(turn.user_text)[:240]
        is_system_data = any(s.get('kind') == 'system_data' for s in turn.sources)
        if turn.assistant_text and not is_system_data:
            entry['assistant_reply'] = kb.redact(turn.assistant_text)[:360]
        kb_titles = [s['title'] for s in turn.sources if s.get('kind') != 'system_data' and s.get('title')]
        if kb_titles:
            entry['matched_topics'] = kb_titles[:3]
        if len(entry) > 1:
            context.append(entry)
    return context


def provider_budget_available(db, row):
    settings = get_settings()
    now = datetime.now(timezone.utc)
    for since, limit in ((now - timedelta(minutes=1), settings.SUPPORT_AI_PER_MINUTE),
            (now - timedelta(days=1), settings.SUPPORT_AI_PER_DAY)):
        count = db.scalar(select(func.count()).select_from(SupportTurn).join(SupportSession).where(
            SupportSession.user_id == row.user_id, SupportTurn.used_provider.is_(True), SupportTurn.created_at > since))
        count += db.scalar(select(func.count()).select_from(AIActivity).where(
            AIActivity.actor_id == row.user_id, AIActivity.feature == 'study', AIActivity.created_at > since)) or 0
        if count >= limit:
            return False
    return True


def provider_answer(db, row, query, body, user):
    used_nlu = False
    result = calculate(query)
    if result is not None:
        row.phase = 'CHAT'
        row.summary = {k: v for k, v in row.summary.items() if k not in
                       ('ai_error', 'support_error', 'data_context', 'data_pending', 'data_retry', 'suggestions')}
        return result, [], False
    math_question = is_calculation(query)
    lookup = None if math_question else (academic.Lookup.model_validate(row.summary['data_retry'])
        if body.action == 'retry' and row.summary.get('data_retry') else
        academic.detect_lookup(query) or academic.resolve_followup(query, row.summary.get('data_pending')))
    if (not math_question and lookup is None and body.action == 'message'
            and not kb.is_greeting(query) and not kb.is_thanks(query) and not kb.is_capabilities_query(query)
            and kb.might_be_academic_data_query(query, row.role)
            and provider_configured() and provider_budget_available(db, row)):
        provider = get_support_provider()
        if hasattr(provider, 'classify_academic'):
            plan = provider.classify_academic(
                role=row.role, query=kb.redact(query), has_context=bool(row.summary.get('data_context')))
            if isinstance(plan, AcademicIntentPlan) and plan.is_academic_lookup and plan.intent:
                code_match = re.search(r'\b(?:mssv|ma sinh vien)\s*[:=]?\s*([a-z0-9_-]+)\b', kb.normalize(query))
                data = plan.model_dump(exclude={'is_academic_lookup'})
                if code_match:
                    data['student_code'] = code_match[1].upper()
                    data['student_name'] = ''
                    data['self_requested'] = False
                if row.role == 'student' and not data.get('student_name') and not data.get('student_code'):
                    data['self_requested'] = True
                try:
                    lookup = academic.Lookup(**data)
                    used_nlu = True
                except ValueError:
                    lookup = None
    if lookup:
        lookup = academic.resolve_context(lookup, row.summary.get('data_context'))
        try:
            # Roll back only the failed lookup, retaining session locks and allowing
            # a safe failure response/audit without falling through to KB or an LLM.
            with db.begin_nested():
                result = academic.execute_lookup(db, user, lookup)
        except HTTPException as exc:
            if exc.status_code not in (403, 404):
                raise
            result = {'academic_report': True, 'status': 'denied'}
            record_audit(db, action='AI_SUPPORT_DATA_ACCESS', user_id=user.id, entity_type='support_session', entity_id=row.id,
                metadata={'intent': lookup.intent, 'tool': 'academic_lookup', 'outcome': 'denied', 'success': False})
        except (SQLAlchemyError, TimeoutError):
            result = {'status': 'unavailable'}
            record_audit(db, action='AI_SUPPORT_DATA_ACCESS', user_id=user.id, entity_type='support_session', entity_id=row.id,
                metadata={'intent': lookup.intent, 'tool': 'academic_lookup', 'outcome': 'unavailable', 'success': False})
        answer, sources, pending = academic.format_result(result, lookup)
        row.phase = 'UNAVAILABLE' if result['status'] == 'unavailable' else 'DATA'
        row.summary = {k: v for k, v in row.summary.items() if k not in ('data_pending', 'data_retry', 'data_context', 'ai_error', 'support_error', 'suggestions')}
        if pending:
            row.summary = {**row.summary, 'data_pending': pending}
        else:
            suggestions = data_followup_suggestions(row.role, result)
            if suggestions:
                row.summary = {**row.summary, 'suggestions': suggestions}
        context = academic.result_context(result, lookup)
        if context is not None:
            row.summary = {**row.summary, 'data_context': context}
        if result['status'] == 'unavailable':
            row.summary = {**row.summary, 'data_retry': lookup.model_dump(mode='json')}
        used_provider = used_nlu
        if result['status'] in ('report', 'results') and provider_configured() and provider_budget_available(db, row):
            used_provider = True
            try:
                answer = format_academic_answer(answer, result, lookup.intent)
            except AIProviderError as exc:
                # A presentation failure never removes valid DB facts or turns
                # into a generated academic answer. No raw provider errors logged.
                ai_trace('academic_presentation', feature='support', parse_success=False, error_code=exc.code)
        return answer, sources, used_provider
    row.summary = {key: value for key, value in row.summary.items() if key not in ('data_pending', 'data_retry', 'data_context', 'suggestions')}
    row.summary = {key: value for key, value in row.summary.items() if key not in ('ai_error', 'support_error')}
    if kb.is_greeting(query):
        row.phase = 'CATEGORY'; row.category = None; row.topic = None
        ai_trace('support_greeting', feature='support', provider_called=False, support_retrieval_count=0)
        return 'Xin chào! Bạn cần hỗ trợ vấn đề nào?', [], False
    if kb.is_thanks(query):
        if row.phase in ('ESCALATE', 'UNAVAILABLE'):
            row.phase = 'CATEGORY'
        return 'Không có gì! Nếu bạn cần tra cứu thêm hoặc gặp vấn đề gì trên ProctoOwl, cứ nhắn cho mình nhé.', [], False
    if kb.is_capabilities_query(query):
        row.phase = 'CATEGORY'; row.category = None; row.topic = None
        overview_text, starter_suggestions = capabilities_overview(row.role)
        row.summary = {**row.summary, 'suggestions': starter_suggestions}
        return overview_text, [], False
    category = kb.infer_category(row.role, query)
    if category:
        row.category = category; row.topic = None
    text = kb.normalize(query)
    session_turns = turns(db, row)
    if row.role == 'student' and any(k in text for k in ('tao de thi', 'tao cau hoi', 'ngan hang cau hoi')):
        row.phase = 'ESCALATE'
        return 'Tài khoản sinh viên không có quyền tạo đề thi hoặc quản lý ngân hàng câu hỏi.', [], False
    if row.role == 'teacher' and 'the sinh vien' in text:
        row.phase = 'ESCALATE'
        return 'Xác thực thẻ sinh viên thuộc luồng của sinh viên và quản trị viên. Tài khoản giảng viên không xác thực thẻ thay sinh viên.', [], False
    if any(k in text for k in ('van gap loi', 'van khong duoc', 'khong giai quyet', 'da thu nhieu lan')) and any(t.sources for t in session_turns):
        row.phase = 'ESCALATE'
        row.summary = {**row.summary, 'confirmed_unresolved': True}
        return 'Bạn vẫn gặp lỗi sau khi thử hướng dẫn. Vấn đề này cần quản trị viên hệ thống kiểm tra.', [], False
    if kb.is_admin_escalation_request(query):
        row.phase = 'ESCALATE'
        return 'Bạn có thể bấm nút **Liên hệ System Admin** bên dưới để gửi yêu cầu trực tiếp tới quản trị viên hệ thống.', [], False
    if kb.is_gibberish(query):
        answer, sources = answer_from_articles(row, [])
        return answer, sources, False
    lexical_articles = [] if math_question else kb.retrieve(row.role, row.category, query + (' ' + body.error_code if body.error_code else ''), db=db)
    articles = list(lexical_articles)
    if articles:
        # Enrich with up to 2 related active articles from the same category so Gemini has full context.
        seen_ids = {a['id'] for a in articles}
        if row.category:
            for extra in kb.articles(db):
                if extra['role'] == row.role and extra['is_active'] and extra['category'] == row.category and extra['id'] not in seen_ids and not extra['requires_admin']:
                    articles.append(extra); seen_ids.add(extra['id'])
                    if len(articles) >= 6:
                        break
    elif not math_question and kb.is_followup_query(query) and any(s.get('kind') != 'system_data' for t in session_turns for s in t.sources):
        prior_ids = list(dict.fromkeys(
            s['id'] for t in reversed(session_turns) for s in t.sources
            if s.get('kind') != 'system_data' and s.get('id')))[:3]
        articles = [a for a in (kb.article_for(row.role, aid, db=db) for aid in prior_ids) if a]
    # Only reviewed KB references, never the prompt or provider response.
    retrieved = {a['id']: a for a in row.summary.get('retrieved_articles', [])}
    retrieved.update({a['id']: {'id': a['id'], 'title': a['title'], 'route': a['route']} for a in lexical_articles})
    row.summary = {**row.summary, 'retrieved_articles': list(retrieved.values())}
    ai_trace('support_retrieval', feature='support', role=row.role, category=row.category,
             support_retrieval_count=len(articles), provider_called=False,
             retrieved_articles=[] if math_question else kb.retrieve(row.role, row.category, query + (' ' + body.error_code if body.error_code else ''), db=db, with_scores=True))
    if not articles and kb.platform_request(query):
        answer, sources = answer_from_articles(row, [])
        return answer, sources, False
    immediate = [lexical_articles[0]] if (lexical_articles and (lexical_articles[0]['requires_admin']
        or '-guide-' in lexical_articles[0]['id'] and any(kb.normalize(k) in text for k in lexical_articles[0]['keywords']))) else []
    if immediate:
        answer, sources = answer_from_articles(row, immediate)
        return answer, sources, False
    if not provider_budget_available(db, row):
        row.phase = 'UNAVAILABLE'
        row.summary = {**row.summary, 'ai_error': {'code': 'AI_RATE_LIMITED', 'message': 'Đã đạt giới hạn AI tạm thời. Vui lòng thử lại sau.'}}
        return 'Đã đạt giới hạn AI tạm thời. Vui lòng thử lại sau. Bạn có thể liên hệ System Admin để được hỗ trợ.', [], False
    # Only an allowlisted, query-free help route may enter provider context.
    route = body.route.split('?')[0].split('#')[0]
    if route not in {a['route'].split('?')[0].split('#')[0] for a in kb.articles(db) if a['role'] == row.role and a['is_active']}:
        route = ''
    try:
        provider = get_support_provider()
        if articles:
            history_context = recent_conversation_context(db, row)
            provider_kwargs = dict(role=row.role, category=row.category, query=kb.redact(query),
                sources=articles, route=route, error_code=body.error_code)
            if history_context:
                provider_kwargs['history'] = history_context
            selected = provider.answer(**provider_kwargs)
            # Validate again at the abstraction boundary (including alternative adapters).
            if set(selected.article_ids) - {a['id'] for a in articles}:
                raise SupportProviderUnavailable()
            chosen = [a for a in articles if a['id'] in selected.article_ids]
            ai_trace('support_selection', feature='support', selected_count=len(chosen), parse_success=True, selected_article_ids=[a['id'] for a in chosen])
            if chosen:
                answer, sources = answer_from_articles(row, chosen,
                    reply=getattr(selected, 'reply', '') or '',
                    summary=getattr(selected, 'summary', '') or '',
                    suggestions=getattr(selected, 'follow_up_suggestions', None) or [])
                if selected.needs_admin:
                    row.phase = 'ESCALATE'
                    row.summary = {k: v for k, v in row.summary.items() if k != 'suggestions'}
                    answer = answer + '\n\nBạn có thể chuyển yêu cầu tới quản trị viên.'
                return answer, sources, True
            if selected.needs_admin and kb.should_use_semantic_kb(query, has_history=bool(session_turns)):
                row.phase = 'ESCALATE'
                row.summary = {k: v for k, v in row.summary.items() if k != 'suggestions'}
                return KNOWLEDGE_NOT_FOUND, [], True
        if kb.platform_request(query):
            answer, sources = answer_from_articles(row, [])
            return answer, sources, True
        # Full Pro Gemini / ChatGPT open Q&A mode for any general, study, coding, writing or open-ended question.
        chat_reply = provider.chat(
            role=row.role, query=kb.redact(query),
            history=full_chat_history(db, row), sources=None, route=route)
        row.phase = 'CHAT'
        row.summary = {k: v for k, v in row.summary.items() if k != 'suggestions'}
        return chat_reply, [], True
    except SupportProviderNotConfigured as exc:
        row.phase = 'UNAVAILABLE'
        row.summary = {**row.summary, 'ai_error': {'code': exc.code, 'message': 'Trợ lý AI hiện chưa được cấu hình'}}
        return 'Trợ lý AI hiện chưa được cấu hình', [], True
    except SupportProviderUnavailable as exc:
        row.phase = 'UNAVAILABLE'
        row.summary = {**row.summary, 'ai_error': {'code': exc.code, 'message': exc.message}}
        return exc.message + ' Bạn có thể liên hệ System Admin để được hỗ trợ.', [], True


def build_summary(db, row):
    history = turns(db, row)
    category = kb.category_for(row.role, row.category)
    issues = [kb.redact(t.user_text) for t in history if t.action in ('topic', 'message') and t.user_text and not kb.is_greeting(t.user_text)]
    steps = list(dict.fromkeys(step for t in history for source in t.sources if source.get('kind') != 'system_data' for step in source['steps']))
    confirmed = bool(row.summary.get('confirmed_unresolved'))
    error = row.summary.get('ai_error') if row.phase == 'UNAVAILABLE' else None
    error = error or provider_status()['error']
    owner = db.get(User, row.user_id)
    topic = next((item for item in (category or {}).get('topics', []) if item['id'] == row.topic), None)
    articles = {a['id']: {'id': a['id'], 'title': a['title'], 'route': a['route']} for t in history for a in t.sources if a.get('kind') != 'system_data'}
    articles.update({a['id']: a for a in row.summary.get('retrieved_articles', [])})
    return {'user_name': owner.full_name, 'role': row.role, 'student_code': owner.student_code,
        'category': (category or {}).get('label', 'Vấn đề khác'), 'subcategory': (topic or {}).get('label'),
        'articles': list(articles.values()), 'issue': '\n'.join(issues) or 'Người dùng yêu cầu hỗ trợ thêm.',
        'steps': steps, 'confirmed_unresolved': confirmed,
        'result': 'Người dùng xác nhận vẫn gặp lỗi.' if confirmed else (
            error['message'] + ' Người dùng yêu cầu chuyển quản trị viên.' if error else
            'Trợ lý AI không khả dụng; người dùng yêu cầu chuyển quản trị viên.' if row.phase == 'UNAVAILABLE'
            else 'Vấn đề ngoài phạm vi tự hỗ trợ; người dùng yêu cầu quản trị viên kiểm tra.')}


def _should_stream_open_chat(db, row, query, body, history):
    if body.action != 'message' or not provider_configured() or not provider_budget_available(db, row):
        return False
    if (kb.is_greeting(query) or kb.is_thanks(query) or kb.is_capabilities_query(query)
            or kb.is_admin_escalation_request(query) or kb.is_gibberish(query)):
        return False
    if kb.platform_request(query):
        return False
    if calculate(query) is not None:
        return False
    if academic.detect_lookup(query) or academic.resolve_followup(query, row.summary.get('data_pending')):
        return False
    if kb.might_be_academic_data_query(query, row.role):
        return False
    text = kb.normalize(query)
    if row.role == 'student' and any(k in text for k in ('tao de thi', 'tao cau hoi', 'ngan hang cau hoi')):
        return False
    if row.role == 'teacher' and 'the sinh vien' in text:
        return False
    if any(k in text for k in ('van gap loi', 'van khong duoc', 'khong giai quyet', 'da thu nhieu lan')) and any(t.sources for t in history):
        return False
    if kb.retrieve(row.role, row.category, query + (' ' + body.error_code if body.error_code else ''), db=db):
        return False
    if kb.is_followup_query(query) and any(s.get('kind') != 'system_data' for t in history for s in t.sources):
        return False
    return hasattr(get_support_provider(), 'stream_chat')


def _sse(event_name, payload):
    return f'event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n'


def _persist_turn(db, row, *, client_id, fingerprint, action, user_text, answer, sources, used_provider):
    row.updated_at = datetime.now(timezone.utc)
    last = db.scalar(select(SupportTurn.created_at).where(SupportTurn.session_id == row.id)
                     .order_by(SupportTurn.created_at.desc()).limit(1))
    created = row.updated_at
    if last:
        created = max(created, (last.replace(tzinfo=timezone.utc) if last.tzinfo is None else last) + timedelta(microseconds=1))
    db.add(SupportTurn(id=uuid4(), session_id=row.id, client_id=client_id, request_hash=fingerprint,
        action=action, user_text=user_text, assistant_text=answer, sources=sources, used_provider=used_provider, created_at=created))


@router.post('/sessions/{session_id}/turns')
def command(session_id: UUID, body: Command, request: Request, background_tasks: BackgroundTasks,
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    exam_guard(db, user)
    # Consistent owner -> conversation -> session locking also serializes AI quotas
    # across sessions and workers. No process-local counters or client role claims.
    initial = owned(db, user, session_id)
    db.scalar(select(User).where(User.id == initial.user_id).with_for_update())
    if initial.conversation_id:
        db.scalar(select(SupportConversation).where(SupportConversation.id == initial.conversation_id).with_for_update())
    row = owned(db, user, session_id, lock=True)
    fingerprint = hashlib.sha256(json.dumps(body.model_dump(mode='json', exclude={'client_id'}), sort_keys=True).encode()).hexdigest()
    previous = db.scalar(select(SupportTurn).where(SupportTurn.session_id == row.id, SupportTurn.client_id == body.client_id))
    if previous:
        if previous.request_hash != fingerprint:
            raise HTTPException(409, 'Retry key already used')
        result = snapshot(db, row); db.commit(); return ok(result)
    if user.role == UserRole.admin and body.action != 'close':
        raise HTTPException(403, 'Administrators may only resolve escalated cases')
    if row.status not in ACTIVE:
        if body.action == 'close' and row.status == 'CLOSED':
            result = snapshot(db, row); db.commit(); return ok(result)
        raise HTTPException(409, detail={'code': 'SUPPORT_SESSION_CLOSED', 'message': 'Cuộc trò chuyện này đã kết thúc. Hãy bắt đầu cuộc trò chuyện mới.'})
    user_text = kb.redact(body.text)
    wants_stream = 'text/event-stream' in (request.headers.get('accept') or '').lower()
    if wants_stream and row.status == 'AI_ACTIVE' and body.action == 'message' and user_text:
        history = turns(db, row)
        if len(history) < 100 and _should_stream_open_chat(db, row, body.text, body, history):
            if not row.category:
                row.category = kb.infer_category(row.role, user_text) or 'other'
            chat_history = full_chat_history(db, row)
            route = body.route.split('?')[0].split('#')[0]
            if route not in {a['route'].split('?')[0].split('#')[0] for a in kb.articles(db) if a['role'] == row.role and a['is_active']}:
                route = ''
            role_val, actor_id, client_id = row.role, user.id, body.client_id
            redacted_query = kb.redact(body.text)
            db.commit()  # Release row locks before streaming external Gemini tokens.

            def sse_stream():
                chunks = []
                ai_error = None
                metrics = provider_metrics()
                started = perf_counter()
                try:
                    provider = get_support_provider()
                    stream = provider.stream_chat(role=role_val, query=redacted_query, history=chat_history, route=route)
                    for delta in measured_stream(stream, metrics):
                        chunks.append(delta)
                        yield _sse('delta', {'text': delta})
                except SupportProviderNotConfigured as exc:
                    ai_error = {'code': exc.code, 'message': 'Trợ lý AI hiện chưa được cấu hình'}
                except AIProviderError as exc:
                    ai_error = {'code': exc.code, 'message': exc.message}
                metrics['latency_ms'] = round((perf_counter() - started) * 1000, 2)
                full_text = kb.redact(''.join(chunks).strip())
                if not full_text and not ai_error:
                    error = AIProviderError('AI_INVALID_RESPONSE')
                    ai_error = {'code': error.code, 'message': error.message}
                with SessionLocal() as sdb:
                    suser = sdb.get(User, actor_id)
                    if suser is None or not suser.is_active:
                        yield _sse('error', {'error': {'code': 'UNAUTHORIZED', 'message': 'Phiên đăng nhập không còn hợp lệ.'}})
                        return
                    try:
                        exam_guard(sdb, suser)
                    except HTTPException as exc:
                        detail = exc.detail if isinstance(exc.detail, dict) else {'code': 'EXAM_IN_PROGRESS', 'message': str(exc.detail)}
                        yield _sse('error', {'error': detail})
                        return
                    sdb.scalar(select(User).where(User.id == actor_id).with_for_update())
                    srow = owned(sdb, suser, session_id, lock=True)
                    existing_turn = sdb.scalar(select(SupportTurn).where(SupportTurn.session_id == srow.id, SupportTurn.client_id == client_id))
                    if existing_turn and existing_turn.request_hash != fingerprint:
                        yield _sse('error', {'error': {'code': 'RETRY_CONFLICT', 'message': 'Mã yêu cầu đã được sử dụng.'}})
                        return
                    if existing_turn or srow.status != 'AI_ACTIVE':
                        snap = jsonable_encoder(snapshot(sdb, srow))
                        sdb.commit()
                        yield _sse('done', {'data': snap})
                        return
                    if ai_error:
                        # A partial answer is useful, but must remain retryable and count as a failure.
                        metrics['provider_failure_count'] = max(metrics['provider_failure_count'], metrics['provider_attempts'], 1)
                        srow.phase = 'UNAVAILABLE'
                        srow.summary = {**{k: v for k, v in srow.summary.items() if k not in ('suggestions', 'support_error')}, 'ai_error': ai_error}
                        final_answer = ai_error['message'] if ai_error['code'] == 'AI_NOT_CONFIGURED' else ai_error['message'] + ' Bạn có thể liên hệ System Admin để được hỗ trợ.'
                        if full_text:
                            final_answer = full_text + '\n\n**Phản hồi bị gián đoạn.** Nội dung trên chưa đầy đủ. Bạn có thể thử lại.'
                    else:
                        srow.phase = 'CHAT'
                        srow.summary = {k: v for k, v in srow.summary.items() if k not in ('suggestions', 'ai_error', 'support_error', 'data_pending', 'data_retry', 'data_context')}
                        final_answer = full_text
                    metrics.update(success=srow.phase != 'UNAVAILABLE', error_code=(ai_error or {}).get('code'), kb_miss=False)
                    sdb.add(AIActivity(id=uuid4(), feature='support', actor_id=suser.id, session_id=srow.id,
                        role=srow.role, category=srow.category, metrics=metrics, created_at=datetime.now(timezone.utc)))
                    _persist_turn(sdb, srow, client_id=client_id, fingerprint=fingerprint, action='message',
                        user_text=user_text, answer=final_answer, sources=[], used_provider=True)
                    # SessionLocal disables autoflush. The done frame must include this turn.
                    sdb.flush()
                    snap = jsonable_encoder(snapshot(sdb, srow))
                    sdb.commit()
                yield _sse('done', {'data': snap})

            return StreamingResponse(sse_stream(), media_type='text/event-stream',
                headers={'Cache-Control': 'no-cache, no-store', 'X-Accel-Buffering': 'no'})
    answer, sources, used_provider, event = '', [], False, None
    if body.action == 'close':
        answer, event = close_session(db, row, user)
    elif body.action == 'reopen':
        raise HTTPException(409, detail={'code': 'SUPPORT_SESSION_CLOSED', 'message': 'Hãy bắt đầu cuộc trò chuyện mới để tiếp tục hỗ trợ.'})
    else:
        if row.status != 'AI_ACTIVE':
            raise HTTPException(409, 'This AI session has ended')
        history = turns(db, row)
        if body.action in ('message', 'topic', 'category', 'retry') and len(history) >= 100:
            row.phase = 'ESCALATE'; answer = 'Phiên hỗ trợ đã có nhiều trao đổi. Bạn có thể chuyển quản trị viên để kiểm tra thêm.'
        elif body.action == 'category':
            category = kb.category_for(row.role, body.value)
            if not category:
                raise HTTPException(422, 'Category not available for your role')
            row.category = body.value; row.topic = None; row.phase = 'DETAIL'
            row.summary = {k: v for k, v in row.summary.items() if k not in ('data_pending', 'data_retry', 'data_context', 'suggestions')}
            user_text = category['label']; answer = 'Bạn đang gặp vấn đề gì? Chọn nội dung bên dưới hoặc mô tả chi tiết.'
        elif body.action == 'clarify':
            if row.summary.get('support_error', {}).get('code') != 'SUPPORT_KNOWLEDGE_NOT_FOUND' or row.phase != 'ESCALATE':
                raise HTTPException(409, 'No missing guidance to clarify')
            row.summary = {key: value for key, value in row.summary.items() if key not in ('support_error', 'suggestions')}
            row.phase = 'DETAIL'
            user_text = 'Thử mô tả chi tiết hơn'
            answer = 'Bạn đang ở màn hình nào, vừa thực hiện thao tác gì và gặp thông báo lỗi nào? Không gửi mật khẩu hoặc dữ liệu đề thi.'
        elif body.action == 'topic':
            category = kb.category_for(row.role, row.category)
            topic = next((t for t in (category or {}).get('topics', []) if t['id'] == body.value), None)
            if not topic:
                raise HTTPException(422, 'Invalid support topic')
            row.topic = topic['id']; user_text = topic['label']
            answer, sources = answer_from_articles(row, [kb.article_for(row.role, topic['article_id'], db=db)])
        elif body.action in ('message', 'retry'):
            if not row.category and body.action == 'message' and not kb.is_greeting(user_text):
                row.category = kb.infer_category(row.role, user_text) or 'other'
            if body.action == 'retry':
                if row.phase != 'UNAVAILABLE':
                    raise HTTPException(409, 'No failed AI request to retry')
                original = next((t for t in reversed(history) if t.action == 'message'), None)
                if not original:
                    raise HTTPException(409, 'No question to retry')
                query = original.user_text; user_text = 'Thử lại trợ lý AI'
            else:
                if not user_text:
                    raise HTTPException(422, 'Enter a support question')
                # Resolve MSSV before outbound-AI redaction. The stored user turn
                # remains redacted, and the RAG provider still receives kb.redact().
                query = body.text
            with measure() as metrics:
                answer, sources, used_provider = provider_answer(db, row, query, body, user)
            metrics.update(success=row.phase != 'UNAVAILABLE', error_code=(row.summary.get('ai_error') or {}).get('code'),
                kb_miss=(row.summary.get('support_error') or {}).get('code') == 'SUPPORT_KNOWLEDGE_NOT_FOUND')
            db.add(AIActivity(id=uuid4(), feature='support', actor_id=user.id, session_id=row.id,
                role=row.role, category=row.category, metrics=metrics, created_at=datetime.now(timezone.utc)))
            exam_guard(db, user)  # An attempt may have started while the provider was running.
        elif body.action in ('resolved', 'unresolved'):
            if row.phase != 'FEEDBACK':
                raise HTTPException(409, 'There is no guidance awaiting feedback')
            if body.action == 'resolved':
                row.status = 'RESOLVED_BY_AI'; row.resolved_at = datetime.now(timezone.utc)
                user_text = 'Đã giải quyết'; answer = 'Vấn đề đã được đánh dấu là đã giải quyết.'
                event = {'type': 'resync', 'session_id': str(row.id), 'recipients': [str(row.user_id)]}
                realtime.enqueue(db, event)
            else:
                row.phase = 'ESCALATE'; row.summary = {**row.summary, 'confirmed_unresolved': True}
                user_text = 'Vẫn gặp lỗi'; answer = 'Vấn đề này cần quản trị viên hệ thống kiểm tra thêm.'
        elif body.action == 'escalate':
            if row.phase not in ('ESCALATE', 'UNAVAILABLE') and provider_configured():
                raise HTTPException(409, 'Try support guidance before escalating')
            row.summary = build_summary(db, row)
            conversation = SupportConversation(id=uuid4(), owner_id=user.id); db.add(conversation); db.flush()
            row.conversation_id = conversation.id; row.status = 'ESCALATED'; row.escalated_at = datetime.now(timezone.utc)
            record_audit(db, action='AI_SUPPORT_ESCALATED', user_id=user.id, entity_type='support_session', entity_id=row.id,
                metadata={'role': row.role, 'category': row.category})
            user_text = 'Liên hệ System Admin'; answer = 'Yêu cầu của bạn đã được chuyển đến quản trị viên hệ thống.'
            summary_text = (f'{user.full_name}\n' + ('Sinh viên' if row.role == 'student' else 'Giảng viên')
                + (f' · {user.student_code}' if user.student_code else '') + '\n\nChủ đề: ' + row.summary['category']
                + '\nVấn đề: ' + row.summary['issue'][:1600] + '\nHướng dẫn đã thử:\n'
                + '\n'.join('- ' + step for step in row.summary['steps'])[:1500] + '\nKết quả: ' + row.summary['result'])
            _, event = append_message(db, conversation, user, summary_text[:4000], body.client_id, kind='case_summary')
    row.updated_at = datetime.now(timezone.utc)
    # Monotonic ordering avoids same-tick/reversed-clock history reordering.
    last = db.scalar(select(SupportTurn.created_at).where(SupportTurn.session_id == row.id)
                     .order_by(SupportTurn.created_at.desc()).limit(1))
    created = row.updated_at
    if last:
        created = max(created, (last.replace(tzinfo=timezone.utc) if last.tzinfo is None else last) + timedelta(microseconds=1))
    db.add(SupportTurn(id=uuid4(), session_id=row.id, client_id=body.client_id, request_hash=fingerprint,
        action=body.action, user_text=user_text, assistant_text=answer, sources=sources, used_provider=used_provider, created_at=created))
    db.commit()
    if event:
        background_tasks.add_task(realtime.after_commit, db, event)
    return ok(snapshot(db, row))

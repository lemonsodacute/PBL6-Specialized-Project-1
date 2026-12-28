"""Private, expiring document sessions. Official questions are written only on import."""
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import base64
import shutil
from pathlib import Path
import re
import unicodedata
from uuid import UUID, uuid4

from filelock import FileLock, Timeout

from app.schemas.question_documents import DraftQuestion
from app.services.question_document_extract import DocumentError, chunk_sections, QUESTION_START

DOCUMENT_ROOT = Path(__file__).resolve().parents[2] / 'private' / 'question-documents'
DOCUMENT_TTL = timedelta(hours=2)


def remove_source(document_id, *, root=None):
    root = root or DOCUMENT_ROOT
    name = str(UUID(str(document_id)))
    folder = root / name
    if folder.exists():
        if folder.resolve().parent != root.resolve():
            raise OSError('Invalid private source directory')
        shutil.rmtree(folder)


def source_image_path(session, image_id):
    name = str(UUID(str(image_id)))
    if not any(image['id'] == name for image in session.get('images', [])):
        raise DocumentError('DOCUMENT_NOT_FOUND', 'Không tìm thấy hình ảnh trong tài liệu.')
    return DOCUMENT_ROOT / str(UUID(session['id'])) / f'{name}.png'


def hydrate_images(session, drafts):
    images = {image['id']: image for image in session.get('images', [])}
    for draft in drafts:
        draft['images'] = [images[item['id']] for item in draft.get('images', []) if item['id'] in images]
    return drafts


def selected_sections(session):
    config = session.get('config') or {}
    first, last, title = (config.get(k) for k in ('page_from', 'page_to', 'section_title'))
    if first or last:
        if (session.get('file_type') != 'pdf' or (first or 1) > (last or 200)
                or max(first or 1, last or 1) > (session.get('page_count') or 0)):
            raise DocumentError('INVALID_DRAFT', 'Khoảng trang không hợp lệ. Kiểm tra trang đầu và trang cuối của PDF.')
    selected = [s for s in session['sections']
                if (not first or (s.get('page') or 0) >= first)
                and (not last or (s.get('page') or 201) <= last)
                and (not title or s.get('section_title', s['label']) == title)]
    if not any(s['text'].strip() for s in selected):
        raise DocumentError('INVALID_DRAFT', 'Không có văn bản đọc được trong phạm vi đã chọn.')
    return selected


def citation_location(source, excerpt):
    """Locate evidence in the same normalized span used by the validator."""
    spans = source.get('_spans')
    if not spans:
        label = source['label']
        if not source.get('page') and source.get('section_title') and source['section_title'] != label:
            label = (source['section_title'] + ' · ' + label)[:255]
        return ([source['page']] if source.get('page') else []), label
    needle = normalized_content(excerpt)
    haystack = normalized_content(source['question_context'])
    matches, labels = set(), set()
    offset = 0
    while needle:
        start = haystack.find(needle, offset)
        if start < 0:
            break
        end = start + len(needle)
        for left, right, page, label in spans:
            if left < end and right > start:
                if page:
                    matches.add(page)
                labels.add(label)
        offset = start + 1
    if not labels:
        raise DocumentError('UNGROUNDED_GENERATION', 'Không xác định được vị trí đoạn trích.')
    return sorted(matches), ' · '.join(sorted(labels))[:255]


def generation_sources(session, sources):
    by_id = {image['id']: image for image in session.get('images', [])}
    result = []
    for source in sources:
        images = []
        required_ids = source.get('image_ids', [])
        # Unpositioned PDF media remains page-local. A vision model may select
        # the relevant picture; a text-only model must never silently ignore it.
        candidate_ids = [image['id'] for image in session.get('images', [])
                         if image.get('page') is not None and image['page'] == source['page']
                         and image.get('position') is None]
        image_ids = list(dict.fromkeys(required_ids + candidate_ids))
        for image_id in image_ids:
            if image_id in by_id:
                try:
                    content = source_image_path(session, image_id).read_bytes()
                except OSError:
                    raise DocumentError('DOCUMENT_NOT_FOUND', 'Hình ảnh nguồn không còn khả dụng. Vui lòng tải lại tài liệu.') from None
                images.append({**by_id[image_id], 'data_base64': base64.b64encode(content).decode('ascii')})
        enriched = {**source, 'images': images, 'image_ids': image_ids,
                    'required_image_ids': required_ids, 'unassigned_page_image_ids': candidate_ids}
        if images and source.get('question_key') is not None:
            parts, spans, offset = [], [], 0
            for section in selected_sections(session):
                if section.get('question_key') != source['question_key']:
                    continue
                text = normalized_content(section['text'])
                if not text:
                    continue
                label = section['label'] if section.get('page') else section.get('section_title') or section['label']
                spans.append((offset, offset + len(text), section.get('page'), label))
                offset += len(text) + 1
                parts.append(section['text'])
            context = '\n'.join(parts)
            enriched['_spans'] = spans
            if len(context) > 16000:
                raise DocumentError('DOCUMENT_TOO_LONG', 'Một câu hỏi có hình ảnh quá dài để gửi đầy đủ cho AI. Vui lòng nhập và review câu hỏi có sẵn hoặc chia nhỏ tài liệu.')
            # Never separate the question's options from its visual evidence.
            enriched['question_context'] = context
        result.append(enriched)
    return result


def normalized_content(value: str) -> str:
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def cleanup_expired(root=None):
    root = root or DOCUMENT_ROOT
    if not root.exists():
        return
    now = datetime.now(timezone.utc)
    for path in root.glob('*.json'):
        try:
            UUID(path.stem)
            data = json.loads(path.read_text(encoding='utf-8'))
            if datetime.fromisoformat(data['expires_at']) <= now:
                with FileLock(str(root / f'{path.stem}.lock'), timeout=0):
                    remove_source(path.stem, root=root)
                    path.unlink(missing_ok=True)
        except (OSError, ValueError, KeyError, Timeout):
            # Ignore files outside the valid session contract.
            continue
    # Clean images from a crash before the atomic session receipt was written.
    for folder in root.iterdir():
        if folder.is_dir():
            try:
                UUID(folder.name)
                if not (root / f'{folder.name}.json').exists() and now.timestamp() - folder.stat().st_mtime >= DOCUMENT_TTL.total_seconds():
                    remove_source(folder.name, root=root)
            except (OSError, ValueError):
                continue
    # Atomic writes normally remove temp files in finally; also clean up a
    # write interrupted by a process crash without retaining its source text.
    for path in root.glob('*.tmp'):
        try:
            session_id, nonce, suffix = path.name.rsplit('.', 2)
            UUID(session_id)
            if len(nonce) == 32 and suffix == 'tmp' and now.timestamp() - path.stat().st_mtime >= DOCUMENT_TTL.total_seconds():
                path.unlink(missing_ok=True)
        except (OSError, ValueError):
            continue


def save_session(session):
    DOCUMENT_ROOT.mkdir(parents=True, exist_ok=True)
    name = str(UUID(session['id']))
    path = DOCUMENT_ROOT / f'{name}.json'
    temporary = DOCUMENT_ROOT / f'{name}.{uuid4().hex}.tmp'
    try:
        temporary.write_text(json.dumps(session, ensure_ascii=False), encoding='utf-8')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def new_session(bank_id, user_id, filename, extracted):
    cleanup_expired()
    now = datetime.now(timezone.utc)
    session = {'id': str(uuid4()), 'bank_id': str(bank_id), 'user_id': str(user_id),
        'file_sha256': extracted.get('file_sha256'), 'filename': Path(filename.replace('\\', '/')).name[:255],
        'expires_at': (now + DOCUMENT_TTL).isoformat(), 'sections': extracted['sections'],
        'chunks': chunk_sections(extracted['sections']), 'warnings': extracted['warnings'],
        'character_count': extracted['character_count'], 'questions': [], 'batches': [],
        'config': None, 'imported': None}
    session.update(file_type=extracted.get('file_type', Path(filename).suffix.lstrip('.').lower()),
                   page_count=extracted.get('page_count'), page_count_estimated=extracted.get('page_count_estimated', False),
                   image_count=extracted.get('image_count', 0), images=[], structure_parsed=True)
    source_text = '\n'.join(section['text'] for section in session['sections'] if section['text'])
    first_question, offset = 0, 0
    for line in source_text.splitlines(keepends=True):
        if QUESTION_START.match(line.strip()) and re.match(r'^\s*(?:Câu|Question)', line, re.I):
            first_question = offset; break
        offset += len(line)
    preview = source_text[first_question:first_question + 1000]
    if len(preview) == 1000 and '\n' in preview[500:]:
        preview = preview[:preview.rfind('\n')]
    session['preview_text'] = preview
    blocks = existing_question_blocks(session['sections'])
    session['structured_question_count'] = len(blocks) if blocks else None
    try:
        for extracted_image in extracted.get('images', []):
            image = {key: value for key, value in extracted_image.items() if key != 'data_base64'}
            image['temp_url'] = f"/question-banks/{bank_id}/documents/{session['id']}/images/{image['id']}"
            session['images'].append(image)
            path = source_image_path(session, image['id'])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(base64.b64decode(extracted_image['data_base64'], validate=True))
        save_session(session)
    except BaseException:
        remove_source(session['id'])
        raise
    return session


@contextmanager
def document_session(document_id: UUID, bank_id, user_id):
    cleanup_expired()
    name = str(document_id)
    DOCUMENT_ROOT.mkdir(parents=True, exist_ok=True)
    try:
        lock = FileLock(str(DOCUMENT_ROOT / f'{name}.lock'), timeout=0.5)
        lock.acquire()
    except Timeout:
        raise DocumentError('DOCUMENT_BUSY', 'Tài liệu đang được xử lý. Vui lòng đợi rồi thử lại.') from None
    try:
        path = DOCUMENT_ROOT / f'{name}.json'
        try:
            session = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raise DocumentError('DOCUMENT_NOT_FOUND', 'Phiên tài liệu không còn khả dụng. Vui lòng tải lại file.') from None
        if session['bank_id'] != str(bank_id) or session['user_id'] != str(user_id):
            raise DocumentError('DOCUMENT_NOT_FOUND', 'Không tìm thấy phiên tài liệu.')
        if datetime.fromisoformat(session['expires_at']) <= datetime.now(timezone.utc):
            remove_source(document_id)
            path.unlink(missing_ok=True)
            raise DocumentError('DOCUMENT_EXPIRED', 'Phiên tài liệu đã hết hạn. Vui lòng tải lại file.')
        # Older generated sessions can lack a quality verdict. Parsed questions
        # from the original file have no AI source chunk and stay editable.
        if (session.get('config') or {}).get('mode') == 'generate':
            for draft in session.get('questions', []):
                if draft.get('source_chunk_id'):
                    ensure_quality_status(draft)
        yield session
    finally:
        lock.release()


def ensure_quality_status(draft):
    from app.services.question_quality import fingerprint
    if not draft.get('quality_check'):
        draft['quality_check'] = dict(status='review', flags=['REVIEW_UNAVAILABLE'], grounded=None,
                                      assessed_difficulty=None, fingerprint=fingerprint(draft))


def public_session(session, *, include_text=False):
    result = {key: session[key] for key in ('id', 'filename', 'expires_at', 'warnings', 'character_count', 'questions')}
    result['batches'] = [{'index': index, 'count': batch['count'], 'complete': batch['complete'],
                          'error': batch.get('error'), 'generated_count': batch.get('generated_count'),
                          'quality_summary': batch.get('quality_summary')}
                         for index, batch in enumerate(session['batches'])]
    if (session.get('config') or {}).get('mode') == 'generate' and (any(draft.get('quality_check') for draft in session['questions']) or any(batch.get('quality_summary') for batch in session['batches'])):
        from app.services.question_quality import summarize
        summaries = [batch.get('quality_summary') or {} for batch in session['batches']]
        result['quality_summary'] = summarize(session['questions'], generated=max(len(session['questions']), sum(value.get('generated', 0) for value in summaries)),
            rejected=sum(value.get('rejected', 0) for value in summaries),
            planned_sources={source for batch in session['batches'] for source in batch.get('requirements', {})})
        for key in ('duplicate', 'unsupported', 'ambiguous'):
            result['quality_summary'][key] += sum(value.get('rejected_reasons', {}).get(key, 0) for value in summaries)
    result['config'] = session['config']
    result['eligible_chunks'] = session.get('eligible_chunks', 0)
    result['section_titles'] = list(dict.fromkeys(s['section_title'] for s in session['sections']
        if s.get('section_title') and not s.get('page')))
    result['imported_count'] = session['imported']['result']['imported_count'] if session['imported'] else None
    for key in ('file_type', 'page_count', 'page_count_estimated', 'image_count', 'images', 'preview_text',
                'structured_question_count', 'structure_parsed'):
        result[key] = session.get(key)
    if include_text:
        result['sections'] = session['sections']
    return result


# Metadata in exported exams is not part of the question's visible text.
# Match complete lines only; never strip phrases from substantive question prose.
QUESTION_POINTS_LINE = re.compile(
    r'^\s*(?:marks?|points?|điểm(?:\s+số)?)\s*[:：]\s*(\d{1,4}(?:[.,]\d{1,2})?)\s*(?:điểm|pts?|points?)?\s*\.?\s*$', re.I,
)
SINGLE_CHOICE_LINE = re.compile(
    r'^\s*(?:chọn\s+(?:một|1)\s+(?:phương\s+án|đáp\s+án)(?:\s+trả\s+lời)?'
    r'|(?:choose|select)\s+(?:one|a\s+single|only\s+one)\s+(?:answer|option))\s*[.!:]?\s*$', re.I,
)
MULTI_CHOICE_LINE = re.compile(
    r'^\s*(?:chọn\s+(?:nhiều\s+(?:phương\s+án|đáp\s+án)(?:\s+trả\s+lời)?'
    r'|tất\s+cả\s+(?:(?:các|những)\s+)?(?:đáp\s+án|phương\s+án)(?:\s+đúng)?)'
    r'|(?:choose|select)\s+(?:at\s+least\s+one\s+answer'
    r'|all\s+(?:(?:correct|that\s+apply)\s+)?(?:answers?|options?)|all\s+that\s+apply))\s*[.!:]?\s*$', re.I,
)


def presentation_line(line: str):
    """Return (metadata_kind, value) for a complete metadata line, else None."""
    line = line.strip()
    matched = QUESTION_POINTS_LINE.fullmatch(line)
    if matched:
        return ('points', Decimal(matched[1].replace(',', '.')))
    if SINGLE_CHOICE_LINE.fullmatch(line):
        return ('type', 'mcq_single')
    if MULTI_CHOICE_LINE.fullmatch(line):
        return ('type', 'mcq_multi')
    return None


def strip_presentation_metadata(text: str):
    """Clean question content while retaining original source excerpts for audit."""
    kept, points, choice_type = [], None, None
    for line in text.splitlines():
        marker = presentation_line(line)
        if marker is None:
            kept.append(line)
        elif marker[0] == 'points':
            points = marker[1]
        else:
            choice_type = marker[1]
    return '\n'.join(kept).strip(), points, choice_type


def existing_question_blocks(sections):
    start = QUESTION_START
    option = re.compile(r'^\s*([A-L])[.):]\s*(.*)$', re.I)
    answer = re.compile(r'^\s*(?:Đáp\s*án(?:\s*đúng)?|Answer|Correct\s*answer)\s*[:\-]\s*(.*)$', re.I)
    explanation = re.compile(r'^\s*(?:Giải\s*thích|Explanation)\s*[:\-]\s*(.*)$', re.I)
    blocks, current = [], None
    for section in sections:
        for line in section['text'].splitlines():
            heading = start.match(line)
            if heading:
                if current:
                    blocks.append(current)
                current = {'pages': [section['page']] if section.get('page') else [], 'content': [heading[2]], 'options': {}, 'answer': '', 'explanation': [],
                           'source': section, 'last': 'content', 'image_ids': [], 'excerpt': [line],
                           'points': None, 'choice_type': None,
                           'explicit_heading': bool(re.match(r'^\s*(?:Câu|Question)', line, re.I))}
                continue
            if current is None or not line.strip():
                continue
            if section.get('page') and section['page'] not in current['pages']:
                current['pages'].append(section['page'])
            current['excerpt'].append(line)
            presentation = presentation_line(line)
            if presentation:
                current['points' if presentation[0] == 'points' else 'choice_type'] = presentation[1]
                continue
            matched = option.match(line)
            matched_answer = answer.match(line)
            matched_explanation = explanation.match(line)
            if matched_answer:
                current['answer'] = matched_answer[1].strip(); current['last'] = 'answer'
            elif matched_explanation:
                current['explanation'].append(matched_explanation[1]); current['last'] = 'explanation'
            elif matched:
                key = matched[1].upper()
                current['options'][key] = matched[2].strip(); current['last'] = key
            elif current['last'] in current['options']:
                key = current['last']; current['options'][key] += ' ' + line.strip()
            elif current['last'] == 'answer':
                current['answer'] += ' ' + line.strip()
            else:
                key = 'explanation' if current['last'] == 'explanation' else 'content'
                current[key].append(line.strip())
        if current and section.get('image_ids') and not (section.get('position') or {}).get('association_unknown'):
            current['image_ids'].extend(section['image_ids'])
    if current:
        blocks.append(current)
    return [block for block in blocks if block['options'] or block['answer'] or block['explicit_heading']]


def parse_existing_questions(sections, *, topic=None, images=None):
    blocks = existing_question_blocks(sections)
    by_id = {image['id']: image for image in images or []}
    if not blocks:
        raise DocumentError('NO_IMPORTABLE_QUESTIONS', 'Chưa tìm thấy câu hỏi có sẵn. Dùng dạng “Câu 1: …”, phương án A/B/C/D và “Đáp án: …”, hoặc chọn tạo từ nội dung.')
    if len(blocks) > 100:
        raise DocumentError('TOO_MANY_DRAFTS', 'Chỉ nhập tối đa 100 câu mỗi lần. Vui lòng tách tài liệu.')
    drafts = []
    for block in blocks:
        content = '\n'.join(block['content']).strip()
        options = block['options']
        answer_text = block['answer']
        answers = [value for value in options.values() if normalized_content(value) == normalized_content(answer_text)] if answer_text else []
        # Accept explicit option labels, never guess letters inside prose.
        if options and not answers and re.fullmatch(r'[A-L](?:\s*(?:[,;/+&]|\band\b|\bvà\b|\s)\s*[A-L])*\.?', answer_text, re.I):
            labels = re.split(r'\s*(?:[,;/+&]|\band\b|\bvà\b|\s+)\s*', answer_text.rstrip('.'), flags=re.I)
            if all(label.upper() in options for label in labels):
                answers = [options[label.upper()] for label in dict.fromkeys(labels)]
        if not options and block['answer']:
            answers = [block['answer']]
        question_type = ('mcq_multi' if len(answers) > 1 or block['choice_type'] == 'mcq_multi' else 'mcq_single') if options else 'essay'
        draft = DraftQuestion(id=uuid4(), content=content, type=question_type,
            topic=topic, default_points=block['points'] if block['points'] is not None else Decimal('1'),
            options=list(options.values()), answers=answers, explanation='\n'.join(block['explanation']),
            source_page=block['source']['page'], source_pages=block['pages'], source_section=' · '.join(dict.fromkeys(filter(None, [block['source'].get('section_title') if not block['source'].get('page') else None, block['source']['label']])))[:255],
            source_excerpt='\n'.join(block['excerpt'])[:6000],
            images=[by_id[image_id] for image_id in dict.fromkeys(block['image_ids']) if image_id in by_id])
        draft.warnings = draft.problems()
        drafts.append(draft.model_dump(mode='json'))
    return drafts


def eligible_chunks(chunks: list[dict]) -> list[dict]:
    # Stratified indices include both ends of a long document. Every request
    # sees at most five 2400-character chunks, never the whole document.
    chunks = [chunk for chunk in chunks if len(normalized_content(chunk['text'])) >= 10]
    # A title page or TOC/page-number stub is not an assessable source. Keep actual
    # numbered questions and image sources, including short questions; omit cover headings.
    def cover_heading(chunk):
        lines = [line.strip() for line in chunk['text'].splitlines() if line.strip()]
        return (not chunk.get('question_number') and not chunk.get('image_ids') and len(lines) >= 3
            and all(line.isupper() and len(line.split()) <= 20 for line in lines))

    def low_info_toc(chunk):
        if chunk.get('question_number') or chunk.get('image_ids'):
            return False
        lines = [line.strip() for line in chunk['text'].splitlines() if line.strip()]
        if not lines:
            return True
        toc_lines = sum(bool(re.search(r'\.{4,}\s*\d+\s*$', line) or re.fullmatch(r'(?:mục\s+lục|table\s+of\s+contents|danh\s+mục\s+(?:hình|bảng))', line, re.I)) for line in lines)
        return toc_lines >= max(1, len(lines) // 2) and len(chunk['text']) < 1200

    chunks = [chunk for chunk in chunks if not cover_heading(chunk)]
    rich_chunks = [chunk for chunk in chunks if not low_info_toc(chunk)]
    if rich_chunks:
        chunks = rich_chunks
    if not chunks:
        raise DocumentError('DOCUMENT_HAS_TOO_LITTLE_TEXT', 'Tài liệu chưa có đủ nội dung để tạo câu hỏi có nguồn. Vui lòng tải tài liệu đầy đủ hơn.')
    return chunks


def generation_plan(chunks: list[dict], count: int) -> list[dict]:
    chunks = eligible_chunks(chunks)
    used = min(len(chunks), count)
    indices = [round(index * (len(chunks) - 1) / (used - 1)) for index in range(used)] if used > 1 else [len(chunks) // 2]
    allocations = [indices[index % used] for index in range(count)]
    batches = []
    for offset in range(0, count, 5):
        group = allocations[offset:offset + 5]
        requirements = Counter(chunks[index]['id'] for index in group)
        batches.append({'count': len(group), 'sources': [chunks[index] for index in dict.fromkeys(group)],
                        'requirements': dict(requirements), 'complete': False})
    return batches

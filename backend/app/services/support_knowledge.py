"""Only managed support articles are indexed; never exam/question-bank tables."""
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata


@lru_cache
def knowledge():
    return json.loads((Path(__file__).resolve().parents[1] / 'support' / 'knowledge.json').read_text(encoding='utf-8'))


def normalize(value):
    return ''.join(c for c in unicodedata.normalize('NFD', value.lower().replace('đ', 'd')) if not unicodedata.combining(c))


def categories(role):
    return knowledge()['categories'].get(role, [])


def category_for(role, category):
    return next((item for item in categories(role) if item['id'] == category), None)


def articles(db=None):
    if db is None:  # Standalone evaluation of the bundled seed library.
        return knowledge()['articles']
    from sqlalchemy import select
    from app.models.entities import SupportArticle
    current = [dict(id=a.id, title=a.title, role=a.role, category=a.category, steps=a.content.splitlines(),
        keywords=a.keywords, route=a.route, is_active=a.is_active, requires_admin=a.requires_admin)
        for a in db.scalars(select(SupportArticle)).all()]
    # Existing installations may not have seeded the new guides. Preserve edits/deactivations.
    seen = {a['id'] for a in current}
    return current + [a for a in knowledge()['articles'] if '-guide-' in a['id'] and a['id'] not in seen]


def seed(db):
    from app.models.entities import SupportArticle
    for a in knowledge()['articles']:
        db.add(SupportArticle(id=a['id'], title=a['title'], role=a['role'], category=a['category'],
            content='\n'.join(a['steps']), keywords=a['keywords'], route=a['route'], is_active=a['is_active'], requires_admin=a['requires_admin']))
    db.flush()


def article_for(role, article_id, db=None):
    return next((a for a in articles(db) if a['role'] == role and a['id'] == article_id and a['is_active']), None)


def redact(value):
    from app.services.ai_privacy import redact_ai_text
    return redact_ai_text(value)


def is_greeting(query):
    return re.sub(r'[^a-z0-9 ]', '', normalize(query)).strip() in {
        'alo', 'hello', 'hi', 'hey', 'xin chao', 'chao', 'chao ban', 'chao tro ly', 'chao ad', 'chao bot',
    }


def is_thanks(query):
    text = re.sub(r'[^a-z0-9 ]', '', normalize(query)).strip()
    if not text or len(text.split()) > 8:
        return False
    # Never swallow a complaint or new question that also says thanks.
    if any(word in text.split() for word in ('nhung', 'van', 'loi', 'khong', 'sao', 'lam', 'bi', 'giup', 'xem')):
        if not re.fullmatch(r'(?:ok |da )?(?:cam on|thank(?:s| you)?|tks|tk)(?: (?:ban|nhieu|nhe|nha|ad|tro ly|bot|nhieu nha|nhieu nhe))?', text):
            return False
    return bool(re.fullmatch(
        r'(?:ok|oke|okay|da|vang|ro|hieu|tuyet|tot)?\s*'
        r'(?:cam on(?: ban| nhieu| nhe| nha| ad| tro ly| bot| nhieu nhe| nhieu nha)?'
        r'|thank(?:s| you)?(?: so much)?|tks|duoc roi|hieu roi|ro roi|ok roi|tot qua|tuyet voi|tam biet|bye)',
        text,
    ))


def is_capabilities_query(query):
    text = re.sub(r'[^a-z0-9 ]', '', normalize(query)).strip()
    if not text or len(text.split()) > 16:
        return False
    return bool(re.search(
        r'\b(ban lam duoc gi|lam duoc gi|ho tro (?:duoc )?(?:nhung )?gi|giup (?:duoc )?(?:nhung )?gi'
        r'|co (?:nhung )?chuc nang gi|ban la ai|tro ly (?:nay )?lam (?:duoc )?gi'
        r'|huong dan su dung tro ly|cach dung tro ly|proctoowl la gi)\b',
        text,
    ))


FOLLOWUP_PATTERNS = (
    'cu the hon', 'chi tiet hon', 'giai thich them', 'huong dan them', 'noi ro hon',
    'buoc tiep theo', 'buoc 1', 'buoc 2', 'buoc 3', 'buoc 4', 'khong thay nut', 'khong tim thay',
    'con cach nao', 'cach khac', 'tren dien thoai', 'tren may tinh', 'tren chrome', 'tren edge',
    'sao nua', 'tiep theo', 'roi sao', 'sau do thi sao', 'van khong thay', 'khong duoc thi sao',
)


def is_gibberish(query):
    """Detect unmistakable single-token nonsense/placeholder input, never real questions."""
    text = normalize(query).strip()
    if not text:
        return True
    tokens = re.findall(r'[a-z0-9]+', text)
    if len(tokens) == 1:
        tok = tokens[0]
        if tok in {'xyzzy', 'asdf', 'asdfg', 'qwerty', 'zxcv', 'foobar', 'blabla'}:
            return True
        if len(tok) >= 5 and not re.search(r'[aeiouy0-9]', tok):
            return True
    return False


def is_admin_escalation_request(query):
    text = re.sub(r'[^a-z0-9 ]', '', normalize(query)).strip()
    return bool(re.search(
        r'\b(lien he (?:system )?admin|gap (?:system )?admin|gap quan tri vien|chuyen (?:cho |toi )?quan tri vien|'
        r'nhan tin voi admin|ho tro tu quan tri vien|can admin ho tro)\b',
        text,
    ))


def is_followup_query(query):
    text = normalize(query).strip()
    return any(pattern in text for pattern in FOLLOWUP_PATTERNS)


_OUT_OF_DOMAIN_PATTERNS = re.compile(
    r'\b(giai phuong trinh|luong giac|tich phan|dao ham|chung minh dinh ly|viet code|lap trinh python|'
    r'dich sang tieng anh|thoi tiet|gia vang|chung khoan|bong da|nau an|ke chuyen cuoi|lam tho)\b'
)

_PLATFORM_SIGNALS = (
    'thi', 'ky thi', 'bai thi', 'de thi', 'kiem tra', 'nop bai', 'lam bai', 'phong thi',
    'diem', 'ket qua', 'cham diem', 'tu luan', 'trac nghiem', 'phuc khao',
    'camera', 'webcam', 'micro', 'microphone', 'am thanh', 'loa', 'thiet bi',
    'the sinh vien', 'mssv', 'khuon mat', 'xac minh', 'xac thuc', 'ho so', 'tai khoan', 'mat khau',
    'lop', 'lop hoc', 'truc tuyen', 'online', 'live', 'buoi hoc', 'phong hoc', 'ban ghi', 'video',
    'giam sat', 'canh bao', 'vi pham', 'gian lan', 'proctor', 'monitor',
    'ngan hang', 'cau hoi', 'word', 'pdf', 'docx', 'tai lieu', 'tao de', 'bao cao', 'csv',
    'trinh duyet', 'man hinh', 'nut', 'trang', 'cai dat', 'thong bao', 'he thong', 'mang', 'loi',
    'sinh vien', 'giang vien', 'quan tri', 'admin', 'proctoowl', 'ai',
)


def should_use_semantic_kb(query, *, has_history=False):
    """Allow Gemini semantic KB matching for real platform questions, never gibberish or homework."""
    text = normalize(query).strip()
    if not text or _OUT_OF_DOMAIN_PATTERNS.search(text):
        return False
    if any(re.search(r'(?<![a-z0-9])' + re.escape(signal) + r'(?![a-z0-9])', text) for signal in _PLATFORM_SIGNALS):
        return True
    if has_history and len(text.split()) >= 2 and any(
        re.search(r'\b' + w + r'\b', text) for w in ('sao', 'nhu the nao', 'duoc khong', 'o dau', 'chi tiet', 'cu the', 'buoc', 'chon', 'bam', 'mo')
    ):
        return True
    return False


def might_be_academic_data_query(query, role):
    """Detect natural Vietnamese academic status/score queries that strict regex missed."""
    text = normalize(query).strip()
    if not text or _OUT_OF_DOMAIN_PATTERNS.search(text):
        return False
    # Never route clear how-to, policy, or explanation questions to DB lookup.
    if re.search(r'\b(lam sao|nhu the nao|o dau|huong dan|cach (?:xem|tinh|tra|tao|vao)|khi nao|bao gio|tai sao|vi sao|co doi duoc|duoc khong|diem duoc tinh|sua diem|diem sai|sai diem)\b', text):
        return False
    data_signals = (
        r'\b(thi xong chua|nop bai chua|lam bai chua|lam xong chua|da thi chua|da nop chua|'
        r'tinh hinh nop|tinh hinh thi|tinh hinh hoc|hoc hanh|ket qua thi|ket qua lam bai|'
        r'diem trung binh|diem cao nhat|diem thap nhat|thi rot|bi rot|khong dat|truot|'
        r'bao nhieu diem|duoc may diem|xem diem|biet diem|co diem chua|'
        r'hom nay co (?:thi|bai|de)|bai nao dang mo|de nao dang mo|'
        r'canh bao|vi pham|giam sat.*(?:nhieu|ai|nao)|lich su (?:thi|lam bai))\b'
    )
    if re.search(data_signals, text):
        return True
    if role == 'teacher' and re.search(r'\b(sinh vien|lop|bai|de)\b', text) and re.search(r'\b(ai|nao|bao nhieu|may|chua|xong|thap|cao|rot|dau|dat)\b', text):
        return True
    return False


# Curated ProctoOwl domain synonyms (Vietnamese & English) so natural user phrasings
# match reviewed KB articles without matching out-of-domain homework or gibberish.
DOMAIN_SYNONYMS = (
    (('webcam', 'bat cam', 'tat cam', 'loi cam', 'khong bat duoc cam', 'hinh anh camera', 'man hinh den'), ('camera',)),
    (('mic', 'micro', 'am thanh', 'thu am', 'nghe khong duoc'), ('microphone',)),
    (('docx', 'doc', 'file word', 'file pdf', 'tai lieu', 'up file', 'upload file', 'sinh cau hoi', 'tao cau hoi bang ai', 'tao bang ai'), ('word', 'pdf', 'tai lieu', 'ngan hang')),
    (('online', 'live', 'livekit', 'buoi hoc', 'phong hoc', 'hoc truc tuyen', 'day truc tuyen'), ('lop hoc truc tuyen', 'truc tuyen')),
    (('profile', 'sdt', 'so dien thoai', 'dien thoai', 'thong tin ca nhan', 'che do toi', 'dark mode'), ('ho so', 'tai khoan', 'cai dat')),
    (('face', 'guong mat', 'nhan dien mat', 'checkin', 'check in', 'truoc khi thi'), ('khuon mat', 'xac minh')),
    (('ocr', 'quet the', 'chup the', 'the sv', 'anh the', 'ma sinh vien', 'doi anh the', 'thay anh the'), ('the sinh vien', 'mssv')),
    (('proctor', 'proctoring', 'monitor', 'monitoring', 'vi pham', 'gian lan', 'canh bao'), ('giam sat', 'canh bao')),
    (('export', 'csv', 'xuat file', 'bang diem', 'diem thi', 'ket qua thi', 'tu luan', 'khi nao co diem', 'chua thay diem'), ('bao cao', 'ket qua', 'diem')),
    (('vao thi', 'khong vao thi', 'khong vao duoc', 'thi khong duoc', 'vao phong thi', 'mo de'), ('vao ky thi', 'xac minh')),
    (('nop bai', 'het gio', 'mat mang', 'rot mang', 'bi thoat', 'out ra', 'thi online'), ('lam bai', 'nop bai', 'ky thi')),
    (('random', 'tron de', 'boc cau hoi', 'de ngau nhien'), ('ngau nhien', 'de thi')),
    (('bi khoa tai khoan', 'khong dang nhap duoc', 'phan quyen', 'mo khoa'), ('bi khoa', 'sai quyen', 'tai khoan')),
)


def expand_query_terms(text):
    extra = []
    for triggers, targets in DOMAIN_SYNONYMS:
        if any(re.search(r'(?<![a-z0-9])' + re.escape(trigger) + r'(?![a-z0-9])', text) for trigger in triggers):
            extra.extend(targets)
    return extra


def infer_category(role, query):
    text = normalize(query).strip()
    # Only exact reviewed labels/aliases may switch context; never guess roles.
    for category in categories(role):
        if text in [normalize(category['label']), category['id'], *category.get('aliases', [])]:
            return category['id']
    return None


def platform_request(query):
    text = normalize(query)
    if _OUT_OF_DOMAIN_PATTERNS.search(text):
        return False
    return bool(re.search(r'\b(proctoowl|procto owl|tai khoan|mat khau|lop hoc truc tuyen|chia se man hinh|'
                          r'nguoi dung|quan tri vien|dang nhap|nop bai thi|vao phong thi|phuc khao|'
                          r'ma sinh vien|ngan hang cau hoi|webcam|camera khong|trong ung dung|tren he thong)\b', text))


def retrieve(role, category, query, db=None, with_scores=False, limit=5):
    text = normalize(query)
    expanded_phrases = expand_query_terms(text)
    expanded_text = (text + ' ' + ' '.join(expanded_phrases)).strip() if expanded_phrases else text
    # Keep domain-critical short words like 'thi' (exam) and 'de' (exam paper)!
    stop = {
        'toi', 'em', 'minh', 'bi', 'khong', 'duoc', 'lam', 'sao', 'cua', 'va', 'co', 'cho', 'gi', 'voi',
        'nay', 'the', 'da', 'can', 'ho', 'tro', 'nhu', 'nao', 'o', 'dau', 'khi', 'hay', 'giup', 'ban',
        'vay', 'nhe', 'nha', 'a', 'oi', 'la', 'ma', 'thi', 'roi', 'bang', 'chi', 'van', 'hon', 'nen',
        'tu', 'lai', 'them', 'nhieu', 'mot', 'hai', 'cac', 'nhung', 'do', 'sau', 'truoc', 'dang', 'se',
        'neu', 'hoac', 've', 'theo', 'tren', 'duoi', 'trong', 'ngoai', 'tai', 'day', 'luc', 'ngan', 'gon',
        'viet', 'giai', 'thich', 'so', 'sanh', 'bang', 'ham', 'voi', 'cung', 'phan', 'cach', 'dung',
    }
    # Retain 'thi' whenever it appears in an exam-related phrase (vao thi, diem thi, ky thi, bai thi, dang thi, thi xong).
    if re.search(r'\b(vao thi|ky thi|bai thi|de thi|diem thi|phong thi|luot thi|truoc thi|dang thi|thi online|thi xong|thi khong|thi rot|di thi)\b', expanded_text):
        stop = stop - {'thi'}
    words = set(re.findall(r'[a-z0-9_]+', expanded_text)) - stop
    ranked = []
    for article in articles(db):
        if article['role'] != role or not article['is_active']:
            continue
        keywords = [normalize(k) for k in [article['title'], *article['keywords']]]
        direct_phrase = any(len(k) >= 3 and re.search(r'(?<![a-z0-9])' + re.escape(k) + r'(?![a-z0-9])', text) for k in keywords)
        expanded_phrase = (not direct_phrase and bool(expanded_phrases) and any(
            len(k) >= 3 and re.search(r'(?<![a-z0-9])' + re.escape(k) + r'(?![a-z0-9])', expanded_text) for k in keywords))
        title_terms = set(re.findall(r'[a-z0-9_]+', ' '.join(keywords))) - stop
        step_terms = set(re.findall(r'[a-z0-9_]+', normalize(' '.join(article['steps'])))) - stop
        title_overlap = len(words & title_terms)
        total_overlap = len(words & (title_terms | step_terms))
        if not direct_phrase and not expanded_phrase and (title_overlap == 0 and total_overlap < 3 or total_overlap < 2):
            continue
        # Category is a ranking hint. A stale selected category must not hide a
        # strong lexical match elsewhere in this user's role-scoped help library.
        score = 12 * direct_phrase + 7 * expanded_phrase + 2 * title_overlap + total_overlap + (2 if article['category'] == category else 0)
        ranked.append((score, article))
    ranked.sort(key=lambda item: item[0], reverse=True)
    if ranked:
        cutoff = max(2, ranked[0][0] * 0.3)
        ranked = [item for item in ranked if item[0] >= cutoff]
    result = ranked[:limit]
    return [{'id': a['id'], 'score': score} for score, a in result] if with_scores else [a for _, a in result]


def public_source(article):
    return {key: article[key] for key in ('id', 'title', 'route', 'steps')}

"""Server-owned event photographs. No caller-supplied paths or public media URLs."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import logging
import re
from uuid import uuid4

from PIL import Image

from app.core.config import settings

logger = logging.getLogger(__name__)
MAX_SAMPLES = 6


def live_samples(evidence, now=None):
    now = now or datetime.now(timezone.utc)
    result = []
    for sample in (evidence or {}).get('snapshots', [])[:MAX_SAMPLES]:
        try:
            expiry = datetime.fromisoformat(sample['expires_at'])
            if re.fullmatch(r'[0-9a-f]{32}', sample['id']) and expiry > now:
                result.append(sample)
        except (KeyError, ValueError, TypeError):
            continue
    return result


def attach(row, frames, created_files):
    """Called inside the event transaction, only for accepted camera events.

    Keep first evidence immutable and append at most six representative samples.
    The caller removes created_files if its DB transaction rolls back.
    """
    if row.is_simulated or row.source in {'LEGACY', 'BROWSER', 'TAB_SWITCH', 'TEST_SIMULATOR'}:
        return
    evidence = dict(row.evidence_json or {'kind': 'metadata'})
    samples = list(evidence.get('snapshots', []))
    seen = {item['timestamp'] for item in samples}
    now = datetime.now(timezone.utc)
    root = settings.PROCTOR_EVIDENCE_ROOT
    for frame in frames:
        if len(samples) >= MAX_SAMPLES:
            break
        stamp = frame.occurred_at.isoformat()
        if stamp in seen:
            continue
        target = None
        created = False
        try:
            with Image.open(BytesIO(frame.content)) as source:
                if source.width*source.height > 2_000_000:
                    raise ValueError('Oversized frame')
                image = source.convert('RGB')
                image.thumbnail((960, 720))
                output = BytesIO()
                # Re-encode pixels only; do not carry EXIF or other upload metadata.
                image.save(output, format='JPEG', quality=82)
                width, height = image.size
            root.mkdir(parents=True, exist_ok=True)
            sample_id = uuid4().hex
            target = root / (sample_id+'.jpg')
            with target.open('xb') as file:
                created = True
                file.write(output.getvalue())
            created_files.append(target)
            samples.append({'id': sample_id, 'timestamp': stamp, 'width': width, 'height': height,
                'bounding_boxes': list(frame.bounding_boxes), 'directions': list(frame.directions),
                'expires_at': (now+timedelta(days=settings.PROCTOR_EVIDENCE_RETENTION_DAYS)).isoformat()})
            seen.add(stamp)
        except (OSError, ValueError):
            if target is not None and created:
                discard([target])
            logger.warning('proctor_evidence_save_unavailable')
    if samples:
        evidence['snapshots'] = samples
    row.evidence_json = evidence


def discard(paths):
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning('proctor_evidence_cleanup_unavailable')


def cleanup_expired():
    """Flat private directory, UUID JPEGs only; never follow symlinks."""
    root = settings.PROCTOR_EVIDENCE_ROOT
    cutoff = (datetime.now(timezone.utc)-timedelta(days=settings.PROCTOR_EVIDENCE_RETENTION_DAYS)).timestamp()
    if not root.is_dir():
        return
    for path in root.glob('*.jpg'):
        if re.fullmatch(r'[0-9a-f]{32}\.jpg', path.name) and not path.is_symlink():
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                logger.warning('proctor_evidence_cleanup_unavailable')

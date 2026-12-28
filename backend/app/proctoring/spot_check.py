"""Server-side doubts about a browser that only ever says "nothing to report".

The browser screens frames and uploads just the suspicious ones, so a modified
page could stay silent for a whole exam. The server therefore asks every camera
attempt for a short burst of frames at random times, and reports an attempt from
which no image has arrived for too long. Silence is a prompt for the teacher to
look, never a violation: a weak network looks exactly the same.

State is per process, like the adapter runtime that analyses the frames.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import random
from threading import Lock
import time
from uuid import UUID

# 12 frames at the local model cadence last over two seconds, which is what the
# object (3 frames, 750 ms) and gaze (2 s) policies need to reach a decision.
FRAMES = 12
INTERVAL_SECONDS = (45, 105)
# Longer than the largest interval plus the browser's 20 s polling period.
SILENCE_SECONDS = 180
# An unanswered request (busy or stopped AI worker) is dropped after this long.
REQUEST_SECONDS = 60
FORGET_SECONDS = 6 * 3600

_random = random.SystemRandom()
_started = time.monotonic()
_lock = Lock()


@dataclass
class _Attempt:
    due: float
    remaining: int = 0  # Frames still to be analysed for the current request; 0 when nothing is pending.
    requested: float = 0
    last_frame: float | None = None
    touched: float = field(default_factory=time.monotonic)


_attempts: dict[UUID, _Attempt] = {}


def _entry(attempt_id: UUID, now: float) -> _Attempt:
    if attempt_id not in _attempts:
        for key in [key for key, item in _attempts.items() if now - item.touched > FORGET_SECONDS]:
            del _attempts[key]
        _attempts[attempt_id] = _Attempt(due=now + _random.uniform(*INTERVAL_SECONDS))
    item = _attempts[attempt_id]
    item.touched = now
    return item


def frames_wanted(attempt_id: UUID) -> int:
    """How many frames the browser must upload now, whatever its own screening says."""
    now = time.monotonic()
    with _lock:
        item = _entry(attempt_id, now)
        if item.remaining and now - item.requested > REQUEST_SECONDS:
            # The AI worker cannot keep up. Stop adding load and try again later.
            item.remaining = 0
            item.due = now + _random.uniform(*INTERVAL_SECONDS)
        if not item.remaining and now >= item.due:
            item.remaining, item.requested = FRAMES, now
        return item.remaining


def frame_received(attempt_id: UUID) -> None:
    now = time.monotonic()
    with _lock:
        _entry(attempt_id, now).last_frame = now


def frame_analysed(attempt_id: UUID) -> None:
    """Only a frame the models actually looked at counts towards a requested check."""
    now = time.monotonic()
    with _lock:
        item = _entry(attempt_id, now)
        if item.remaining:
            item.remaining -= 1
            if not item.remaining:
                item.due = now + _random.uniform(*INTERVAL_SECONDS)


def input_status(attempt_id: UUID, started_at: datetime | None) -> str:
    """'missing' when a running camera attempt has sent no image for too long, else 'ok'."""
    now = time.monotonic()
    with _lock:
        item = _attempts.get(attempt_id)
        last_frame = item.last_frame if item else None
    if last_frame is None:
        # Nothing yet: count from the start of the attempt, or of this server after a restart.
        last_frame = _started
        if started_at:
            started = started_at if started_at.tzinfo else started_at.replace(tzinfo=timezone.utc)
            last_frame = max(last_frame, now - (datetime.now(timezone.utc) - started).total_seconds())
    return 'missing' if now - last_frame > SILENCE_SECONDS else 'ok'

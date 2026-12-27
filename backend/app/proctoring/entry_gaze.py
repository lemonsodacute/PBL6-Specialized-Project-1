"""Temporary neutral-pose samples bound to a single, short-lived entry proof."""
import asyncio
from dataclasses import dataclass, field
from uuid import UUID

from fastapi import HTTPException
from app.proctoring.local_worker import LocalWorkerAdapter
from app.proctoring.adapters import MonitoringFrame


@dataclass
class _Window:
    adapter: LocalWorkerAdapter = field(default_factory=lambda: LocalWorkerAdapter('gaze'))
    busy: bool = False
    snapshot: dict | None = None


_windows: dict[UUID, _Window] = {}


def _expire(proof_id):
    window = _windows.pop(proof_id, None)
    if window and not window.busy and window.adapter.client is not None:
        asyncio.create_task(window.adapter.stop())


def _error(code, message, status=409):
    return HTTPException(status, detail={'code': code, 'message': message, 'details': None})


def prepared_baseline(proof_id: UUID):
    # Called under the student and proof locks, after validating proof and TTL.
    window = _windows.get(proof_id)
    if not window or not window.snapshot:
        raise _error('GAZE_NOT_READY', 'Chưa xác định được mốc nhìn thẳng. Vui lòng thử lại.')
    return window.snapshot


async def sample(proof_id: UUID, frame: MonitoringFrame, remaining: float):
    window = _windows.get(proof_id)
    if not window:
        if len(_windows) >= 128:
            raise _error('GAZE_BUSY', 'Hệ thống đang bận. Vui lòng thử lại.', 503)
        window = _windows[proof_id] = _Window()
        asyncio.get_running_loop().call_later(remaining, _expire, proof_id)
    adapter = window.adapter
    if window.busy:
        raise _error('GAZE_BUSY', 'Đang xử lý ảnh trước.')
    if window.snapshot or (adapter.previous and (frame.occurred_at - adapter.previous).total_seconds() < .1):
        return adapter.calibration_progress()
    window.busy = True
    try:
        if adapter.client is None:
            await adapter.start(None)
        observation = await adapter.read_observation(frame)
        # No evidence buffer, logging of samples, temporal events or exam clock.
        adapter.direction_predictions(observation, frame.occurred_at)
        window.snapshot = adapter.baseline_snapshot()
        progress = adapter.calibration_progress()
        if adapter.preview_face:
            progress['face'] = adapter.preview_face
        return progress
    except Exception as exc:
        _windows.pop(proof_id, None)
        raise _error('GAZE_UNAVAILABLE', 'Chưa kết nối được bộ theo dõi hướng nhìn. Vui lòng thử lại.', 503) from exc
    finally:
        try:
            if window.snapshot or proof_id not in _windows:
                await adapter.stop()
                adapter.client = None
        finally:
            window.busy = False

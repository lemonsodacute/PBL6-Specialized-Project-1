import json
import logging
import math
from collections import defaultdict, deque
from statistics import median
import httpx
from app.core.config import settings
from app.proctoring.adapters import RawPrediction
from app.proctoring.contracts import EvidenceSummary, SafeMetadata
from app.proctoring.diagnostics import diagnostic
from app.proctoring.gaze_window import GazeWindow
from app.proctoring.evidence_buffer import GazeEvidenceBuffer
from proctor_worker.protocol import KEY_FILE, URL, Result

logger = logging.getLogger('app.proctoring.gaze_calibration')

# Numerical scales retain the previous defaults; eye values now use local iris
# coordinates (versioned separately from legacy blendshapes). These are review
# defaults requiring webcam validation; each direction must persist for 2 seconds.
GAZE_YAW_SCALE = 20.0
GAZE_PITCH_SCALE = 15.0
GAZE_EYE_H_SCALE = 0.35
GAZE_EYE_V_SCALE = 0.30
GAZE_ENTER = 1.0
GAZE_EXIT = 0.8
GAZE_CALIBRATION_SECONDS = 3.0
GAZE_CALIBRATION_MIN_FRAMES = 15
GAZE_ROLL_THRESHOLD = 25.0
GAZE_MAX_GAP_SECONDS = .6
GAZE_CALIBRATION_TIMEOUT = 15.0
GAZE_RECOVERY_FRAMES = 3
# Bounds reject obvious away poses; modest off-axis camera baselines remain valid.
CALIBRATION_LIMITS = dict(yaw=18., pitch=12., roll=15., eye_h=.25, eye_v=.22)
CALIBRATION_SPREAD = dict(yaw=6., pitch=6., roll=6., eye_h=.12, eye_v=.12)
IRIS_KEYS = ('iris_left_x', 'iris_left_y', 'iris_right_x', 'iris_right_y')
DIRECTION_STATES = {
    'LIEC_SANG_TRAI': 'GAZE_LEFT', 'LIEC_SANG_PHAI': 'GAZE_RIGHT',
    'LIEC_LEN_TREN': 'GAZE_UP', 'LIEC_XUONG_DUOI': 'GAZE_DOWN',
    'QUAY_SANG_TRAI': 'HEAD_LEFT', 'QUAY_SANG_PHAI': 'HEAD_RIGHT',
    'NGUA_LEN_TREN': 'HEAD_UP', 'CUI_XUONG_BAN': 'HEAD_DOWN',
    'NGHIENG_TRAI': 'HEAD_TILT_LEFT', 'NGHIENG_PHAI': 'HEAD_TILT_RIGHT',
}



class LocalWorkerAdapter:
    def __init__(self, module):
        self.module = module
        self.client = None
        self.previous = None
        self.latest_calibration_sample = None
        # Stored on the per-attempt adapter, never in the shared inference
        # worker, to prevent baseline mixing between different students.
        self.gaze_baseline = None
        self.gaze_calibration_start = None
        self.gaze_calibration_samples = deque(maxlen=120)
        self.gaze_smooth = defaultdict(lambda: deque(maxlen=3))
        self.gaze_direction = None
        self.gaze_valid_frames = 0
        self.gaze_last_pose = None
        self.gaze_calibration_status = 'COLLECTING'
        self.gaze_calibration_attempt_start = None
        self.gaze_measurement_source = None
        self.gaze_directions = set()
        self.gaze_state = 'GAZE_INVALID'
        self.head_state = 'HEAD_INVALID'
        self.gaze_window = GazeWindow()
        self.evidence_buffer = GazeEvidenceBuffer()

    def baseline_snapshot(self):
        if self.gaze_baseline is None:
            return None
        return {'version': 1, 'source': self.gaze_measurement_source, 'values': dict(self.gaze_baseline)}

    def restore_baseline(self, snapshot):
        if not snapshot:
            return
        source, values = snapshot.get('source'), snapshot.get('values')
        keys = set(CALIBRATION_LIMITS) | (set(IRIS_KEYS) if source == 'iris_pnp' else set())
        if (snapshot.get('version') != 1 or source not in ('blendshape', 'iris_pnp')
                or not isinstance(values, dict) or set(values) != keys
                or any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in values.values())):
            raise ValueError('Invalid stored gaze baseline')
        if self.baseline_snapshot() != snapshot:
            self.gaze_baseline = dict(values)
            self.gaze_measurement_source = source
            self.gaze_calibration_status = 'READY'
            self.reset_tracking()

    def calibration_progress(self):
        # Public status only. No biometric coordinates or behavioral verdicts.
        return {'status': self.gaze_calibration_status,
                'valid_frames': min(GAZE_CALIBRATION_MIN_FRAMES, len(self.gaze_calibration_samples)),
                'required_frames': GAZE_CALIBRATION_MIN_FRAMES}

    async def start(self, context):
        key = KEY_FILE.read_text(encoding='ascii').strip()
        if len(key) < 32:
            raise RuntimeError('Invalid worker credential')
        self.client = httpx.AsyncClient(base_url=URL, headers={'X-Proctor-Worker-Key':key},
            timeout=settings.PROCTOR_MODEL_TIMEOUT, trust_env=False, follow_redirects=False)
        diagnostic('adapter_started', module=self.module, worker_url=URL)

    async def stop(self):
        if self.client:
            await self.client.aclose()

    async def process_frame(self, frame):
        diagnostic('worker_request', trace=frame.trace_id, module=self.module)
        response = await self.client.post('/infer', params={'module':self.module},
            headers={'Content-Type':frame.content_type, **({'X-Proctor-Trace':frame.trace_id} if frame.trace_id else {})}, content=frame.content)
        diagnostic('worker_response', trace=frame.trace_id, module=self.module, status=response.status_code)
        if response.status_code == 429:
            raise httpx.PoolTimeout('Worker busy')
        response.raise_for_status()
        result = Result.model_validate_json(response.content)
        observation = getattr(result, self.module)
        diagnostic('worker_observation', trace=frame.trace_id, module=self.module,
            status=observation.status if observation else 'MISSING',
            **({'face_detected':observation.face_detected} if self.module == 'gaze' and observation else
               {'detections':dict((label,sum(box.class_name == label for box in observation.detections))
                    for label in ('cell phone','person','book','smartwatch'))} if observation else {}))
        if observation is None or observation.status != 'OK':
            raise RuntimeError('Module unavailable')
        if self.module == 'gaze':
            predictions = self.gaze_predictions(observation, frame.occurred_at)
            self.evidence_buffer.observe(frame, self.gaze_directions,
                valid=self.gaze_baseline is not None and self.gaze_state != 'GAZE_INVALID')
            if settings.ENVIRONMENT.lower() in {'development', 'dev', 'local'} and settings.PROCTOR_GAZE_CALIBRATION:
                self.latest_calibration_sample = {
                    'timestamp': frame.occurred_at.isoformat(),
                    'yaw': observation.yaw,
                    'pitch': observation.pitch,
                    'roll': observation.roll,
                    'gaze_ratio': observation.gaze_ratio,
                    'eye_h': observation.eye_h,
                    'eye_v': observation.eye_v,
                    'blink': observation.blink,
                    'face_detected': observation.face_detected,
                    'raw_direction': observation.raw_status,
                    'tracking_valid': observation.tracking_valid,
                    'quality_reason': observation.quality_reason,
                    'calibration_status': self.gaze_calibration_status,
                    'calibration_frames': len(self.gaze_calibration_samples),
                    'baseline': self.gaze_baseline,
                    'direction': self.gaze_direction,
                    'gaze_state': self.gaze_state,
                    'head_state': self.head_state,
                    'directions': sorted(self.gaze_directions),
                    'measurement_source': self.gaze_measurement_source,
                    **{key: getattr(observation, key) for key in IRIS_KEYS},
                }
                logger.info('gaze_calibration %s', json.dumps(self.latest_calibration_sample,
                    allow_nan=False, separators=(',', ':')))
            return predictions
        groups = defaultdict(list)
        for box in observation.detections:
            groups[box.class_name].append(box)
        candidates = []
        for label in ('cell phone', 'book', 'smartwatch', 'headphone', 'person'):
            boxes = sorted(groups[label], key=lambda box: box.confidence, reverse=True)
            needed = 2 if label == 'person' else 1
            if len(boxes) < needed:
                continue
            candidates.append(RawPrediction(label='multiple_people' if needed == 2 else label,
                confidence=boxes[needed-1].confidence, occurred_at=frame.occurred_at,
                evidence=EvidenceSummary(timestamp=frame.occurred_at, bounding_boxes=[b.bbox for b in boxes[:20]])))
        return candidates

    def reset_tracking(self):
        self.gaze_smooth.clear()
        self.gaze_direction = None
        self.gaze_directions.clear()
        self.gaze_state = 'GAZE_INVALID'
        self.head_state = 'HEAD_INVALID'
        self.gaze_valid_frames = 0
        self.gaze_last_pose = None
        if self.gaze_baseline is None:
            self.gaze_calibration_start = None
            self.gaze_calibration_samples.clear()

    def gaze_predictions(self, observation, stamp):
        predictions = self.direction_predictions(observation, stamp)
        pattern = self.gaze_window.update(stamp.timestamp(), self.gaze_directions,
            valid=self.gaze_baseline is not None and self.gaze_state != 'GAZE_INVALID')
        if pattern:
            predictions.append(RawPrediction(label='LIEC_LAP_LAI', occurred_at=stamp,
                metadata=SafeMetadata(label='LIEC_LAP_LAI', gaze_window=pattern)))
        return predictions

    def direction_predictions(self, observation, stamp):
        neutral = [RawPrediction(label='BINH_THUONG', occurred_at=stamp)]
        if self.previous is not None and stamp <= self.previous:
            self.reset_tracking()
            return neutral
        if self.previous is not None and (stamp-self.previous).total_seconds() > GAZE_MAX_GAP_SECONDS:
            self.reset_tracking()
        self.previous = stamp
        if self.gaze_calibration_attempt_start is None:
            self.gaze_calibration_attempt_start = stamp
        if (self.gaze_baseline is None and
                (stamp-self.gaze_calibration_attempt_start).total_seconds() >= GAZE_CALIBRATION_TIMEOUT):
            self.gaze_calibration_status = 'NEEDS_NEUTRAL'
        if observation.status != 'OK' or observation.face_detected is None:
            self.reset_tracking()
            return neutral
        if not observation.face_detected:
            self.reset_tracking()
            return [RawPrediction(label='KHONG_THAY_MAT', occurred_at=stamp)]
        # Missing blendshapes must not fall back to uncalibrated absolute pitch
        # or an iris ratio that cannot resolve vertical gaze.
        if (not observation.tracking_valid or observation.blink is not False
                or any(value is None for value in (observation.yaw, observation.pitch,
                    observation.roll, observation.eye_h, observation.eye_v))
                or max(abs(observation.yaw), abs(observation.pitch), abs(observation.roll)) > 60):
            self.reset_tracking()
            return neutral
        return self.calibrated_gaze_predictions(observation, stamp)

    def calibrated_gaze_predictions(self, observation, stamp):
        """Independent head/eye evidence, with a per-attempt neutral baseline.

        Iris coordinates are never converted to degrees or added to head angles.
        The temporal policy subsequently requires 2 seconds of the SAME label.
        """
        values = {key: getattr(observation, key) for key in CALIBRATION_LIMITS}
        neutral = [RawPrediction(label='BINH_THUONG', occurred_at=stamp)]
        source = observation.measurement_source
        if self.gaze_measurement_source is not None and source != self.gaze_measurement_source:
            # A worker upgrade must never reinterpret a frozen baseline.
            self.reset_tracking()
            if self.gaze_baseline is not None:
                self.gaze_calibration_status = 'INCOMPATIBLE'
                return neutral
        self.gaze_measurement_source = source
        if self.gaze_baseline is not None:
            self.gaze_calibration_status = 'READY'
        if source == 'iris_pnp':
            values.update({key: getattr(observation, key) for key in IRIS_KEYS})
        pose = tuple(values[key] for key in ('yaw', 'pitch', 'roll'))
        if self.gaze_last_pose is not None and max(abs(a-b) for a, b in zip(pose, self.gaze_last_pose)) > 25:
            # Treat abrupt pose changes as unknown until several subsequent
            # valid observations agree. A real sustained turn will recover.
            self.reset_tracking()
            self.gaze_last_pose = pose
            return neutral
        self.gaze_last_pose = pose
        self.gaze_valid_frames += 1
        if self.gaze_baseline is None:
            neutral_quality = dict(values)
            if source == 'iris_pnp' and observation.reference_pose is not None:
                # Generic PnP templates can have a constant individual pitch
                # offset. Preserve the existing neutral gate in its original
                # MediaPipe coordinate system; freeze the actual PnP median.
                neutral_quality.update(zip(('yaw', 'pitch', 'roll'), observation.reference_pose))
            if any(abs(neutral_quality[key]) > limit for key, limit in CALIBRATION_LIMITS.items()):
                self.reset_tracking()
                return neutral
            if self.gaze_calibration_start is None:
                self.gaze_calibration_start = stamp
            self.gaze_calibration_samples.append(values)
            elapsed = (stamp-self.gaze_calibration_start).total_seconds()
            if elapsed < GAZE_CALIBRATION_SECONDS or len(self.gaze_calibration_samples) < GAZE_CALIBRATION_MIN_FRAMES:
                return neutral
            samples = list(self.gaze_calibration_samples)
            # Central 80% range rejects motion while permitting isolated outliers.
            stable = True
            spread = {**CALIBRATION_SPREAD, **{key: .12 for key in IRIS_KEYS if key in values}}
            for key, limit in spread.items():
                ordered = sorted(sample[key] for sample in samples)
                if ordered[int(.9*(len(ordered)-1))] - ordered[int(.1*(len(ordered)-1))] > limit:
                    stable = False
            if not stable:
                self.reset_tracking()
                return neutral
            self.gaze_baseline = {key: float(median(sample[key] for sample in samples)) for key in values}
            self.gaze_calibration_status = 'READY'
            self.gaze_smooth.clear()
            return neutral

        for key, value in values.items():
            self.gaze_smooth[key].append(value)
        if self.gaze_valid_frames < GAZE_RECOVERY_FRAMES or len(self.gaze_smooth['yaw']) < 3:
            return neutral
        smooth = {key: median(samples) for key, samples in self.gaze_smooth.items()}
        base = self.gaze_baseline
        hx = (smooth['yaw']-base['yaw']) / GAZE_YAW_SCALE
        hy = (smooth['pitch']-base['pitch']) / GAZE_PITCH_SCALE
        ex = (smooth['eye_h']-base['eye_h']) / GAZE_EYE_H_SCALE
        ey = (smooth['eye_v']-base['eye_v']) / GAZE_EYE_V_SCALE
        if source == 'iris_pnp':
            dx = [smooth[f'iris_{side}_x']-base[f'iris_{side}_x'] for side in ('left', 'right')]
            dy = [smooth[f'iris_{side}_y']-base[f'iris_{side}_y'] for side in ('left', 'right')]
            if abs(dx[0]-dx[1]) > .35 or abs(dy[0]-dy[1]) > .35:
                self.reset_tracking()
                return neutral
            ex, ey = sum(dx) / (2 * GAZE_EYE_H_SCALE), sum(dy) / (2 * GAZE_EYE_V_SCALE)
        roll = (smooth['roll']-base['roll']) / GAZE_ROLL_THRESHOLD
        strengths = {
            'QUAY_SANG_PHAI': max(0., hx), 'QUAY_SANG_TRAI': max(0., -hx),
            'NGUA_LEN_TREN': max(0., hy), 'CUI_XUONG_BAN': max(0., -hy),
            'LIEC_SANG_PHAI': max(0., ex), 'LIEC_SANG_TRAI': max(0., -ex),
            'LIEC_LEN_TREN': max(0., ey), 'LIEC_XUONG_DUOI': max(0., -ey),
            # Image-clockwise roll tilts the head toward the student's LEFT.
            'NGHIENG_TRAI': max(0., roll), 'NGHIENG_PHAI': max(0., -roll),
        }
        # Every direction owns its hysteresis and temporal episode. Simultaneous
        # eye/head signals cannot suppress each other or borrow elapsed time.
        self.gaze_directions = {label for label, strength in strengths.items()
            if strength > GAZE_ENTER or (label in self.gaze_directions and strength >= GAZE_EXIT)}
        self.gaze_direction = max(self.gaze_directions, key=strengths.get) if self.gaze_directions else None
        eyes = [label for label in self.gaze_directions if label.startswith('LIEC_')]
        heads = [label for label in self.gaze_directions if label not in eyes]
        self.gaze_state = DIRECTION_STATES[max(eyes, key=strengths.get)] if eyes else 'GAZE_CENTER'
        self.head_state = DIRECTION_STATES[max(heads, key=strengths.get)] if heads else 'HEAD_NEUTRAL'
        if not self.gaze_directions:
            return neutral
        return [RawPrediction(label=label, occurred_at=stamp, metadata=SafeMetadata(label=label))
                for label in sorted(self.gaze_directions)]

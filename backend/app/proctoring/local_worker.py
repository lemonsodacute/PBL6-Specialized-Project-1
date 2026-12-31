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
from app.proctoring.local_policy import (OBJECT_LABELS, OBJECT_MIN_CONFIDENCE, OBJECT_WARNING_CONFIDENCE,
    PERSON_CONTEXT_CONFIDENCE,
    box_area, box_iou, overlaps_eyewear, touches_frame)
from app.proctoring.evidence_buffer import GazeEvidenceBuffer
from proctor_worker.protocol import KEY_FILE, URL, Result

logger = logging.getLogger('app.proctoring.gaze_calibration')

# Building HTTPX's default trust store per adapter stalls the event loop when
# many cameras start together. Share only the immutable transport settings.
# Each attempt still owns its client, credentials, observations and buffer.
_WORKER_SSL_CONTEXT = httpx.create_ssl_context(trust_env=False)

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
GAZE_MAX_GAP_SECONDS = 1.4
BLINK_GRACE_SECONDS = .6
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



def beside_torso(box, person):
    """A hand can extend past the person box, especially at the lower camera edge."""
    x1, y1, x2, y2 = box
    left, top, right, bottom = person
    cy = (y1 + y2) / 2
    if not top + (bottom - top) / 3 <= cy <= bottom:
        return False
    # Require actual overlap with the torso. A detached screen at the edge,
    # a face-level proposal or a tiny background object stays review-only.
    overlap = max(0, min(right, x2) - max(left, x1))
    return (overlap >= .15 * (x2 - x1)
            and y2 - y1 >= .15 * (bottom - top)
            and x2 - x1 <= .65 * (right - left))


REVIEWED_LABELS = tuple(OBJECT_LABELS)


def object_candidates(groups, label, face=None):
    people = [p.bbox for p in groups['person'] if p.confidence >= PERSON_CONTEXT_CONFIDENCE]
    # Only phones and books are commonly mistaken for each other.
    rival = {'cell phone': 'book', 'book': 'cell phone'}.get(label)
    candidates = []
    for box in groups[label]:
        if box.confidence < OBJECT_MIN_CONFIDENCE[OBJECT_LABELS[label]] or not box_area(box.bbox):
            continue
        conflicts = [b for b in groups.get(rival, ()) if (b.confidence >= OBJECT_MIN_CONFIDENCE[OBJECT_LABELS[rival]]
                        or b.confidence >= max(.30, .55 * box.confidence))
                     and box_iou(b.bbox, box.bbox) >= .45]
        # One region with competing labels produces at most one review suggestion.
        if any((b.confidence, b.class_id) > (box.confidence, box.class_id) for b in conflicts):
            continue
        # One disputed region should not also create an independent laptop alert.
        if label == 'laptop' and any(
                b.confidence >= OBJECT_MIN_CONFIDENCE[OBJECT_LABELS[other]] and box_iou(b.bbox, box.bbox) >= .35
                for other in ('cell phone', 'book') for b in groups.get(other, ())):
            continue
        overlaps_laptop = label in ('book', 'cell phone') and any(
            box_iou(b.bbox, box.bbox) >= .35 for b in groups.get('laptop', ()))
        if (conflicts or overlaps_laptop
                or (label == 'headphone' and overlaps_eyewear(box.bbox, face))):
            context = 'ambiguous'
        elif not people:
            context = 'unknown'
        else:
            x1, y1, x2, y2 = box.bbox
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            matches = [(t,b) for l,t,r,b in people if l < cx < r and t < cy < b]
            if not matches:
                context = 'foreground' if (label in ('cell phone', 'book', 'laptop', 'smartwatch')
                    and any(beside_torso(box.bbox, p) for p in people)) else 'background'
            elif label in ('cell phone', 'book', 'laptop') and all(cy < t + (b-t) / 3 for t,b in matches):
                # Keep small face-level proposals for review, but don't discard
                # a clearly visible item held up in front of the camera.
                clear_item = box.confidence >= OBJECT_WARNING_CONFIDENCE and any(
                    y2 - y1 >= .20 * (b - t) for t, b in matches)
                context = 'foreground' if clear_item else 'ambiguous'
            else:
                context = 'foreground'
        complete = not touches_frame(box.bbox)
        clear = complete and context == 'foreground' and box.confidence >= OBJECT_WARNING_CONFIDENCE
        candidates.append(((clear, context == 'foreground', complete, box.confidence), box, context))
    return candidates


class LocalWorkerAdapter:
    def __init__(self, module):
        self.module = module
        self.client = None
        self.previous = None
        self.latest_calibration_sample = None
        self.preview_face = None
        self.face_box = None  # Latest face from the gaze module, set by the runtime.
        # Stored on the per-attempt adapter, never in the shared inference
        # worker, to prevent baseline mixing between different students.
        self.gaze_baseline = None
        self.gaze_calibration_start = None
        self.last_neutral_sample = None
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
                'valid_frames': GAZE_CALIBRATION_MIN_FRAMES if self.gaze_baseline is not None else min(GAZE_CALIBRATION_MIN_FRAMES, len(self.gaze_calibration_samples)),
                'required_frames': GAZE_CALIBRATION_MIN_FRAMES}

    async def start(self, context):
        key = KEY_FILE.read_text(encoding='ascii').strip()
        if len(key) < 32:
            raise RuntimeError('Invalid worker credential')
        self.client = httpx.AsyncClient(base_url=URL, headers={'X-Proctor-Worker-Key':key},
            timeout=settings.PROCTOR_MODEL_TIMEOUT, trust_env=False, follow_redirects=False,
            verify=_WORKER_SSL_CONTEXT)
        diagnostic('adapter_started', module=self.module, worker_url=URL)

    async def stop(self):
        if self.client:
            await self.client.aclose()

    async def read_observation(self, frame):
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
                    for label in (*REVIEWED_LABELS, 'person'))} if observation else {}))
        if observation is None or observation.status != 'OK':
            raise RuntimeError('Module unavailable')
        return observation

    async def process_frame(self, frame):
        observation = await self.read_observation(frame)
        if self.module == 'gaze':
            predictions = self.gaze_predictions(observation, frame.occurred_at)
            self.evidence_buffer.observe(frame, self.gaze_directions,
                valid=self.valid_direction_sample())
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
        preview = [b for b in observation.detections if b.class_name not in REVIEWED_LABELS]
        for label in (*REVIEWED_LABELS, 'person'):
            boxes = sorted(groups[label], key=lambda box: box.confidence, reverse=True)
            metadata = SafeMetadata()
            if label in REVIEWED_LABELS:
                ranked = object_candidates(groups, label, self.face_box)
                if not ranked:
                    continue
                (clear, *_), best, context = max(ranked, key=lambda item: item[0])
                boxes = [best]
                metadata = SafeMetadata(object_context=context, label=label, model_version='yolo26n_lan4_6cls')
                if clear or label in ('laptop', 'smartwatch'):
                    preview.append(best)
            elif label == 'person' and boxes:
                # Ignore near-identical proposals for the same person.
                boxes = [boxes[0], *(b for b in boxes[1:] if box_iou(boxes[0].bbox, b.bbox) < .85)]
            needed = 2 if label == 'person' else 1
            if len(boxes) < needed:
                continue
            candidates.append(RawPrediction(label='multiple_people' if needed == 2 else label,
                confidence=boxes[needed-1].confidence, occurred_at=frame.occurred_at, metadata=metadata,
                evidence=EvidenceSummary(timestamp=frame.occurred_at, bounding_boxes=[b.bbox for b in boxes[:20]])))
        self.preview_boxes = [{'class_id': b.class_id, 'bbox': b.bbox} for b in preview[:32]]
        if settings.ENVIRONMENT.lower() in {'development', 'dev', 'local'}:
            self.raw_preview_boxes = [{'class_id': b.class_id, 'bbox': b.bbox}
                                      for b in observation.detections[:32]]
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
            self.last_neutral_sample = None
            self.gaze_calibration_samples.clear()

    def valid_direction_sample(self):
        # Unknown eyes alone are not a neutral return. A measured head turn
        # is still usable for the short-glance window and its evidence.
        return self.gaze_baseline is not None and (
            self.gaze_state != 'GAZE_INVALID' or bool(self.gaze_directions))

    def gaze_predictions(self, observation, stamp):
        predictions = self.direction_predictions(observation, stamp)
        pattern = self.gaze_window.update(stamp.timestamp(), self.gaze_directions,
            valid=self.valid_direction_sample())
        if pattern:
            predictions.append(RawPrediction(label='LIEC_LAP_LAI', occurred_at=stamp,
                metadata=SafeMetadata(label='LIEC_LAP_LAI', gaze_window=pattern)))
        return predictions

    def direction_predictions(self, observation, stamp):
        self.preview_face = None
        if observation.status == 'OK':
            reason = observation.quality_reason
            if not observation.face_detected:
                reason = 'missing'
            elif observation.blink:
                reason = 'eyes'
            if reason or observation.face_bbox:
                self.preview_face = {'bbox': observation.face_bbox, 'status': reason or 'detected'}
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
        # An ordinary blink is not a calibration sample. Allow it to drop out
        # only inside the existing gap between valid neutral observations.
        # Never bridge a blink while timing a head turn or an eye movement.
        if self.gaze_baseline is None and self.last_neutral_sample is not None:
            gap_limit = BLINK_GRACE_SECONDS if observation.blink else GAZE_MAX_GAP_SECONDS
            if (stamp-self.last_neutral_sample).total_seconds() > gap_limit:
                self.reset_tracking()
            elif (observation.blink is True
                  and (observation.tracking_valid or (observation.quality_reason == 'eyes'
                       and observation.reference_pose is not None))
                  and observation.measurement_source == self.gaze_measurement_source
                  and all(value is not None and abs(value) <= limit for value, limit in
                          zip(observation.reference_pose or (observation.yaw, observation.pitch, observation.roll),
                              (CALIBRATION_LIMITS['yaw'], CALIBRATION_LIMITS['pitch'], CALIBRATION_LIMITS['roll'])))):
                return neutral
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
            if ((source == 'iris_pnp' and (observation.binocular_down or 0.) >= .50)
                    or any(abs(neutral_quality[key]) > limit for key, limit in CALIBRATION_LIMITS.items())):
                self.reset_tracking()
                return neutral
            if self.gaze_calibration_start is None:
                self.gaze_calibration_start = stamp
            self.last_neutral_sample = stamp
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

        # Keep auxiliary scores out of the frozen geometry and all stored samples.
        if source == 'iris_pnp':
            self.gaze_smooth['binocular_down'].append(observation.binocular_down or 0.)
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
        eyes_valid = True
        if source == 'iris_pnp':
            dx = [smooth[f'iris_{side}_x']-base[f'iris_{side}_x'] for side in ('left', 'right')]
            dy = [smooth[f'iris_{side}_y']-base[f'iris_{side}_y'] for side in ('left', 'right')]
            if abs(dx[0]-dx[1]) > .35 or abs(dy[0]-dy[1]) > .35:
                # The worker already validated pose and tracking. During a
                # turn one iris can be foreshortened. Drop only eye directions.
                eyes_valid = False
                ex = ey = 0.
            else:
                ex, ey = sum(dx) / (2 * GAZE_EYE_H_SCALE), sum(dy) / (2 * GAZE_EYE_V_SCALE)
                # Lids move with the iris. Two open eyes and a measured drop
                # from the personal baseline can corroborate small excursions.
                # A blink, head pitch or the auxiliary score alone cannot trigger.
                if (smooth['binocular_down'] >= .48 and abs(hx) < .9 and abs(hy) < 1.07
                        and abs(ex) < .65 and max(dy) < -.025 and sum(dy) / 2 <= -.09):
                    ey = min(ey, -1.01)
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
        self.gaze_state = DIRECTION_STATES[max(eyes, key=strengths.get)] if eyes else (
            'GAZE_CENTER' if eyes_valid else 'GAZE_INVALID')
        self.head_state = DIRECTION_STATES[max(heads, key=strengths.get)] if heads else 'HEAD_NEUTRAL'
        if not self.gaze_directions:
            return neutral
        return [RawPrediction(label=label, occurred_at=stamp, metadata=SafeMetadata(label=label))
                for label in sorted(self.gaze_directions)]

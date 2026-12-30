"""Review-only severity policy for actual isolated-worker observations.

The worker returns detections and gaze states, NOT a severity label.
These are provisional PBL6 demonstration thresholds, not clinically or
empirically calibrated cheating assessments. A HIGH event requires human review
and does not change exam grades or automatically terminate an attempt.
"""


def _policy(*, duration, gap, severity, confidence=None, elevated_at=None, elevated=None):
    policy = dict(minimum_duration_ms=duration, maximum_gap_ms=gap,
                  cooldown_ms=15000, severity=severity,
                  absence_reset_ms=500 if confidence is not None else 0)
    if confidence is not None:
        policy['confidence_threshold'] = confidence
    if elevated_at is not None:
        policy.update(elevated_confidence_threshold=elevated_at, elevated_severity=elevated)
    return policy


def touches_frame(box):
    x1, y1, x2, y2 = box
    # Camera input is scaled to 640px wide. YOLO's normalized float can
    # be 0.99998 even when the box ends on the final pixel of the image.
    return min(x1, y1, 1 - x2, 1 - y2) <= 0.5 / 640


def box_area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def box_iou(a, b):
    intersection = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    union = box_area(a) + box_area(b) - intersection
    return intersection / union if union else 0


OBJECT_MIN_CONFIDENCE = .50
OBJECT_WARNING_CONFIDENCE = .75


# Items that share one policy: one held by or worn by the student prompts them
# and counts toward the lock at once. A teacher can dismiss a wrong detection.
REVIEWED_OBJECTS = {'object_phone': 'điện thoại', 'object_book': 'sách', 'object_headphone': 'tai nghe'}


def overlaps_eyewear(box, face):
    # Eyeglass hinges are frequent headphone proposals.
    if not face:
        return False
    left, top, right, bottom = face
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return (left + .07 * (right-left) <= cx <= right - .07 * (right-left)
            and top + .22 * (bottom-top) <= cy <= top + .57 * (bottom-top))


def object_review_reason(provider, kind, prediction):
    """Why a detection needs a teacher first. None means that it counts now."""
    if provider != 'local_yolo' or kind not in REVIEWED_OBJECTS:
        return None
    boxes = prediction.evidence.bounding_boxes if prediction.evidence else ()
    # Clear, faint and edge views of one held object are a single incident, so
    # that a wavering confidence never counts the same object several times.
    if boxes and prediction.metadata.object_context == 'foreground':
        return None
    if boxes and all(map(touches_frame, boxes)):
        return 'clipped'
    if not boxes:
        return 'unknown'
    return prediction.metadata.object_context or 'unknown'


def local_models():
    # The worker's proposal threshold is lower than the event thresholds.
    # Verification uses a single upload in flight. Network + remote DB latency
    # may exceed the capture interval; never infer continuity from a single pair.
    object_policies = {
        **{kind: _policy(duration=750, gap=1800, severity='medium', confidence=OBJECT_MIN_CONFIDENCE,
                         elevated_at=OBJECT_WARNING_CONFIDENCE, elevated='high') for kind in REVIEWED_OBJECTS},
        'object_prohibited': _policy(duration=450, gap=900, severity='medium',
                                     confidence=.25, elevated_at=.70, elevated='high'),
        # The worker labels this only after detecting at least TWO people.
        'person_in_background': _policy(duration=600, gap=1800, severity='medium',
                                        confidence=.25, elevated_at=.70, elevated='high'),
    }
    gaze_policies = {
        # Short-glance window already confirms its own measured-time/count
        # criteria. Keep it distinct from continuous 2s HIGH events.
        'gaze_repeated': dict(minimum_duration_ms=0, maximum_gap_ms=600,
                             cooldown_ms=10000, severity='medium'),
        # Browser inference + tunnel round trips can exceed 600 ms. Require
        # at least three actual no-face observations spanning >=2 seconds.
        # One detected face or a gap above 1.2 s interrupts the sequence.
        'face_not_detected': _policy(duration=2000, gap=1200, severity='low'),
        # Match the third-training demo: 2 continuous seconds before HIGH.
        # Gaze angles require local validation; these are review signals only.
        'gaze_away': _policy(duration=2000, gap=1400, severity='high'),
        'head_turned': _policy(duration=2000, gap=1400, severity='high'),
    }
    return {
        'local_yolo': dict(enabled=True, source='OBJECT', label='Giám sát vật thể',
            frame_interval_ms=250,
            label_map={
                'cell phone': 'object_phone', 'book': 'object_book',
                'smartwatch': 'object_prohibited', 'headphone': 'object_headphone',
                'multiple_people': 'person_in_background',
            }, policies=object_policies),
        # Blendshape inference adds CPU work. 200ms gaze sampling avoids
        # oversubscribing the same local worker; YOLO keeps its own 250ms
        # cadence independently.
        'local_gaze': dict(enabled=True, source='FACE', label='Theo dõi hiện diện và hướng nhìn',
            frame_interval_ms=200,
            label_map={
                'KHONG_THAY_MAT': 'face_not_detected',
                'LIEC_LAP_LAI': 'gaze_repeated',
                'LIEC_SANG_TRAI': 'gaze_away', 'LIEC_SANG_PHAI': 'gaze_away',
                'LIEC_LEN_TREN': 'gaze_away', 'LIEC_XUONG_DUOI': 'gaze_away',
                'QUAY_SANG_TRAI': 'head_turned', 'QUAY_SANG_PHAI': 'head_turned',
                'NGHIENG_DAU': 'head_turned',
                'NGHIENG_TRAI': 'head_turned', 'NGHIENG_PHAI': 'head_turned',
                'CUI_XUONG_BAN': 'head_turned', 'NGUA_LEN_TREN': 'head_turned',
            }, policies=gaze_policies),
    }

"""Single-image, stateless adaptation of the supplied GazeAndHeadTracker."""
import math
import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks.python import BaseOptions
from mediapipe.tasks.python.vision import FaceLandmarker, FaceLandmarkerOptions
from .protocol import Gaze, MODELS

# Apache-2.0 MediaPipe canonical_face_model.obj, vertices in landmark order:
# https://github.com/google-ai-edge/mediapipe/blob/master/mediapipe/modules/face_geometry/data/canonical_face_model.obj
POSE_INDICES = (1, 4, 6, 33, 133, 362, 263, 61, 291, 152, 10, 168)
POSE_POINTS = np.array([
    (0, -1.126865, 7.475604), (0, -.463170, 7.586580), (0, 2.473255, 5.788627),
    (-4.445859, 2.663991, 3.173422), (-1.856432, 2.585245, 3.757904),
    (1.856432, 2.585245, 3.757904), (4.445859, 2.663991, 3.173422),
    (-2.456206, -4.342621, 4.283884), (2.456206, -4.342621, 4.283884),
    (0, -9.403378, 4.264492), (0, 8.261778, 4.481535), (0, 3.271027, 5.236015),
], dtype=np.float64) * [1, -1, -1]  # OpenCV: x-right, y-down, z-forward.


def camera_matrix(width, height):
    # Unknown webcam intrinsics: approximate focal length; no claim of gaze degrees.
    focal = float(max(width, height))
    return np.array([[focal, 0, width / 2], [0, focal, height / 2], [0, 0, 1.]])


def pnp_head_pose(landmarks, width, height):
    points = np.array([(landmarks[i].x * width, landmarks[i].y * height)
                       for i in POSE_INDICES], dtype=np.float64)
    if not np.isfinite(points).all() or np.linalg.matrix_rank(points-points.mean(axis=0)) < 2:
        raise ValueError('Degenerate pose landmarks')
    camera = camera_matrix(width, height)
    ok, rvec, tvec = cv2.solvePnP(POSE_POINTS, points, camera, None, flags=cv2.SOLVEPNP_SQPNP)
    if not ok or not np.isfinite(rvec).all() or not np.isfinite(tvec).all():
        raise ValueError('Pose solve failed')
    ok, rvec, tvec = cv2.solvePnP(POSE_POINTS, points, camera, None, rvec, tvec,
                                  useExtrinsicGuess=True, flags=cv2.SOLVEPNP_ITERATIVE)
    r, _ = cv2.Rodrigues(rvec)
    projected, _ = cv2.projectPoints(POSE_POINTS, rvec, tvec, camera, None)
    span = np.linalg.norm(points[3] - points[6])
    error = np.sqrt(np.mean(np.sum((projected[:, 0] - points)**2, axis=1)))
    if (not ok or not np.isfinite(error) or span < 16 or error / span > .08
            or np.min((r @ POSE_POINTS.T + tvec)[2]) <= 0):
        raise ValueError('Unreliable pose fit')
    yaw = math.atan2(-r[2, 0], math.hypot(r[0, 0], r[1, 0]))
    pitch = -math.atan2(r[2, 1], r[2, 2])
    roll = math.atan2(r[1, 0], r[0, 0])
    return tuple(map(math.degrees, (yaw, pitch, roll)))


def normalized_irises(landmarks, width, height):
    """Eye-local coordinates: +x student's right, +y up, neutral near zero.

    Both axes rotate with the eye corners. Divide x by corner span and y by
    upper/lower lid aperture, so translation/resizing/in-plane roll cancel.
    MediaPipe left eye is image-right in the unmirrored input.
    """
    xy = np.array([(p.x * width, p.y * height) for p in landmarks])
    result = {}
    for name, a, b, iris, top, bottom in (
            ('right', 33, 133, 468, (159, 158), (145, 153)),
            ('left', 362, 263, 473, (385, 386), (380, 374))):
        axis = xy[b] - xy[a]
        span = np.linalg.norm(axis)
        if span < 8:
            raise ValueError('Eye too small')
        axis /= span
        down = np.array([-axis[1], axis[0]])
        upper, lower = xy[list(top)].mean(axis=0), xy[list(bottom)].mean(axis=0)
        aperture = np.dot(lower-upper, down)
        if not .10 <= aperture / span <= .65:
            raise ValueError('Closed or invalid eye')
        x = 1 - 2 * np.dot(xy[iris]-xy[a], axis) / span
        y = 1 - 2 * np.dot(xy[iris]-upper, down) / aperture
        if not np.isfinite([x, y]).all() or max(abs(x), abs(y)) > 1.3:
            raise ValueError('Iris outside eye')
        result[f'iris_{name}_x'] = float(x)
        result[f'iris_{name}_y'] = float(y)
    return result

def head_pose(transform):
    transform = np.asarray(transform, dtype=float)
    if (transform.shape != (4, 4) or not np.isfinite(transform).all()
            or not np.allclose(transform[3], [0, 0, 0, 1], atol=1e-4)):
        raise ValueError('Invalid face transform')
    # MediaPipe maps its canonical face to the metric camera, both y-up/z-out.
    # Convert both bases to x-right/y-down/z-in, so a frontal rotation is identity.
    basis = np.diag([1., -1., -1.])
    rotation = basis @ transform[:3, :3] @ basis
    u, scales, vt = np.linalg.svd(rotation)
    # SVD alone also turns a zero/singular/sheared matrix into a plausible R.
    if scales[-1] < 1e-6 or scales[0] / scales[-1] > 1.1:
        raise ValueError('Non-rigid face transform')
    r = u @ vt  # Remove scale before extracting Euler angles.
    if np.linalg.det(r) <= 0:
        raise ValueError('Invalid face rotation')
    # Rz(roll) Ry(yaw) Rx(tilt). Negate tilt for positive pitch looking up.
    yaw = math.atan2(-r[2, 0], math.hypot(r[0, 0], r[1, 0]))
    pitch = -math.atan2(r[2, 1], r[2, 2])
    roll = math.atan2(r[1, 0], r[0, 0])
    return tuple(map(math.degrees, (yaw, pitch, roll)))


def eye_from_blendshapes(scores):
    """Convert MediaPipe eyeLook* scores into horizontal/vertical gaze and blink.

    Positive horizontal means the student's anatomical right, matching yaw;
    positive vertical means up. CSS mirroring never changes these signs.
    These unitless scores are not physical gaze angles or confidence scores.
    """
    def value(name):
        score = scores.get(name)
        if score is None or not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError('Missing/invalid eye measurement')
        return float(score)
    left_h = value('eyeLookInLeft') - value('eyeLookOutLeft')
    right_h = value('eyeLookOutRight') - value('eyeLookInRight')
    left_v = value('eyeLookUpLeft') - value('eyeLookDownLeft')
    right_v = value('eyeLookUpRight') - value('eyeLookDownRight')
    blink = max(value('eyeBlinkLeft'), value('eyeBlinkRight')) > .5
    # Avoid inventing a direction from one corrupted/occluded eye.
    if not blink and (abs(left_h-right_h) > .35 or abs(left_v-right_v) > .35):
        raise ValueError('Inconsistent binocular measurements')
    horizontal = (left_h + right_h) / 2
    vertical = (left_v + right_v) / 2
    return horizontal, vertical, blink


def face_rectangle(landmarks):
    # Clip the preview to the camera image, never the measurements used for pose.
    if len(landmarks) < 468:
        return None, False
    xy = np.array([(p.x, p.y) for p in landmarks[:468]])
    if not np.isfinite(xy).all():
        return None, False
    low, high = xy.min(axis=0), xy.max(axis=0)
    partial = bool(np.any(low < 0) or np.any(high > 1))
    x1, y1, x2, y2 = np.clip([*low, *high], 0., 1.)
    return ((x1, y1, x2, y2) if x2 > x1 and y2 > y1 else None), partial


def valid_landmarks(landmarks, width, height):
    if len(landmarks) < 478:
        return False
    xyz = np.array([(p.x, p.y, p.z) for p in landmarks])
    if not np.isfinite(xyz).all():
        return False
    # Key face and eye landmarks must be visible inside the source image.
    xy = xyz[:, :2]
    key = xy[list(POSE_INDICES) + [468, 473, 159, 158, 145, 153, 385, 386, 380, 374]]
    if np.any(key < 0) or np.any(key > 1):
        return False
    pixel = xy * [width, height]
    for a, b, iris in ((33, 133, 468), (362, 263, 473)):
        span = np.linalg.norm(pixel[b] - pixel[a])
        if span < 8:
            return False
        projection = np.dot(pixel[iris]-pixel[a], pixel[b]-pixel[a]) / span**2
        if not -.15 <= projection <= 1.15:
            return False
    return True


class GazeAndHeadTracker:
    def __init__(self):
        options = FaceLandmarkerOptions(base_options=BaseOptions(
            model_asset_path=str(MODELS / 'face_landmarker.task')), num_faces=2,
            output_face_blendshapes=True, output_facial_transformation_matrixes=True)
        self.mesh = FaceLandmarker.create_from_options(options)

    def close(self):
        self.mesh.close()

    def analyze_frame(self, bgr):
        h, w = bgr.shape[:2]
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        result = self.mesh.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
        if not result.face_landmarks:
            return Gaze(status='OK', face_detected=False, raw_status='KHONG_THAY_MAT')
        if len(result.face_landmarks) != 1:
            return Gaze(status='OK', face_detected=True, tracking_valid=False,
                        quality_reason='multiple_faces', raw_status='TRACKING_UNRELIABLE')
        bbox, partial = face_rectangle(result.face_landmarks[0])

        def invalid(reason):
            return Gaze(status='OK', face_detected=True, face_bbox=bbox, tracking_valid=False,
                        quality_reason=reason, raw_status='TRACKING_UNRELIABLE')

        if not valid_landmarks(result.face_landmarks[0], w, h):
            return invalid('out_of_frame' if partial else 'landmarks')
        if not result.facial_transformation_matrixes:
            return invalid('pose')
        try:
            reference_pose = head_pose(result.facial_transformation_matrixes[0])
            yaw, pitch, roll = pnp_head_pose(result.face_landmarks[0], w, h)
        except (ValueError, np.linalg.LinAlgError, cv2.error):
            return invalid('pose')
        if max(map(abs, (yaw, pitch, roll, *reference_pose))) > 60:
            return invalid('pose')
        # Keep the legacy iris ratio for diagnostics/older callers, but do not
        # use it as the sole direction detector. Its absolute thresholds vary
        # substantially with camera position and eye geometry.
        ratio = None
        xy = np.array([(p.x*w, p.y*h) for p in result.face_landmarks[0]])
        if len(xy) > 473:
            ratios = []
            for start, end, iris in ((33, 133, 468), (362, 263, 473)):
                width = np.linalg.norm(xy[end] - xy[start])
                if width >= 1:
                    ratios.append(np.linalg.norm(xy[iris] - xy[start]) / width)
            if len(ratios) == 2:
                ratio = float(np.mean(ratios))
        if not result.face_blendshapes:
            return invalid('eyes')
        scores = {category.category_name: category.score for category in result.face_blendshapes[0]}
        try:
            # Check both open eyes before using any downward movement hint.
            _, _, blink = eye_from_blendshapes(scores)
            if blink:
                return Gaze(status='OK', face_detected=True, face_bbox=bbox, tracking_valid=False,
                            quality_reason='eyes', blink=True, raw_status='GAZE_INVALID',
                            measurement_source='iris_pnp', reference_pose=reference_pose)
            irises = normalized_irises(result.face_landmarks[0], w, h)
            eye_h = (irises['iris_left_x'] + irises['iris_right_x']) / 2
            eye_v = (irises['iris_left_y'] + irises['iris_right_y']) / 2
        except ValueError:
            return invalid('eyes')
        return Gaze(status='OK', face_detected=True, face_bbox=bbox, yaw=yaw, pitch=pitch, roll=roll,
                    gaze_ratio=ratio, eye_h=eye_h, eye_v=eye_v, blink=blink,
                    binocular_down=min(scores['eyeLookDownLeft'], scores['eyeLookDownRight']),
                    measurement_source='iris_pnp', reference_pose=reference_pose,
                    **irises, raw_status='UNCALIBRATED')

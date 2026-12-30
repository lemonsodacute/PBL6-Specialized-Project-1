from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .yolo_model import LABELS

BACKEND = Path(__file__).resolve().parents[1]
MODELS = BACKEND / 'models/proctoring/multitier'
KEY_FILE = BACKEND / 'private/proctor-worker.key'
URL = 'http://127.0.0.1:8765'


class Raw(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Detection(Raw):
    class_id: int = Field(ge=0, lt=len(LABELS))
    class_name: str
    confidence: float = Field(ge=0, le=1)
    bbox: tuple[float, float, float, float]  # Normalized xyxy, original frame coordinates.

    @model_validator(mode='after')
    def check_box(self):
        x1, y1, x2, y2 = self.bbox
        if LABELS[self.class_id] != self.class_name or not (0 <= x1 <= x2 <= 1 and 0 <= y1 <= y2 <= 1):
            raise ValueError('Invalid detection')
        return self


class Objects(Raw):
    status: Literal['OK', 'UNAVAILABLE']
    detections: list[Detection] = Field(default_factory=list, max_length=300)


class Gaze(Raw):
    status: Literal['OK', 'UNAVAILABLE']
    face_detected: bool | None = None
    # Display only. These normalized coordinates never enter the exam baseline.
    face_bbox: tuple[float, float, float, float] | None = None
    # Presence is distinct from usable geometry. An occluded/partial face is
    # not a direction observation and must break temporal continuity.
    tracking_valid: bool = True
    quality_reason: Literal['multiple_faces', 'landmarks', 'out_of_frame', 'pose', 'eyes'] | None = None
    yaw: float | None = Field(default=None, ge=-90, le=90)
    pitch: float | None = Field(default=None, ge=-180, le=180)
    roll: float | None = Field(default=None, ge=-180, le=180)
    gaze_ratio: float | None = Field(default=None, ge=0)
    # Version the coordinate system: never compare iris values to old blendshapes.
    measurement_source: Literal['blendshape', 'iris_pnp'] = 'blendshape'
    # MediaPipe rigid-transform pose is only a neutral-collection quality gate.
    # PnP yaw/pitch/roll above remain the calibrated head-motion measurements.
    reference_pose: tuple[float, float, float] | None = None
    iris_left_x: float | None = Field(default=None, ge=-1.3, le=1.3)
    iris_left_y: float | None = Field(default=None, ge=-1.3, le=1.3)
    iris_right_x: float | None = Field(default=None, ge=-1.3, le=1.3)
    iris_right_y: float | None = Field(default=None, ge=-1.3, le=1.3)
    eye_h: float | None = Field(default=None, ge=-1.3, le=1.3)
    eye_v: float | None = Field(default=None, ge=-1.3, le=1.3)
    # Minimum of both open eyes' downward blendshape scores. Ephemeral only.
    binocular_down: float | None = Field(default=None, ge=0, le=1)
    blink: bool | None = None
    raw_status: str | None = None

    @model_validator(mode='after')
    def measurements(self):
        if self.face_bbox is not None:
            x1, y1, x2, y2 = self.face_bbox
            if (self.status != 'OK' or not self.face_detected or self.quality_reason == 'multiple_faces'
                    or not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1)):
                raise ValueError('Invalid face rectangle')
        if self.reference_pose is not None and max(map(abs, self.reference_pose)) > 180:
            raise ValueError('Invalid reference pose')
        if self.measurement_source == 'iris_pnp' and self.tracking_valid and self.status == 'OK' and self.face_detected:
            if None in (self.iris_left_x, self.iris_left_y, self.iris_right_x, self.iris_right_y,
                        self.eye_h, self.eye_v):
                raise ValueError('Incomplete binocular iris observation')
            if (abs(self.eye_h-(self.iris_left_x+self.iris_right_x)/2) > 1e-6
                    or abs(self.eye_v-(self.iris_left_y+self.iris_right_y)/2) > 1e-6):
                raise ValueError('Inconsistent iris average')
        if self.status == 'OK':
            if self.face_detected is None or not self.raw_status:
                raise ValueError('Missing face observation')
            if self.face_detected and self.tracking_valid and (None in (self.yaw, self.pitch, self.roll)
                    or (self.gaze_ratio is None and (self.eye_h is None or self.eye_v is None))
                    or (self.eye_h is None) != (self.eye_v is None)):
                raise ValueError('Incomplete pose')
        return self


class Result(Raw):
    object_detection: Objects | None = None
    gaze: Gaze | None = None
    timings_ms: dict[str, float]


def reference_state(yaw, pitch, ratio):
    if yaw < -18:
        return 'QUAY_SANG_TRAI'
    if yaw > 18:
        return 'QUAY_SANG_PHAI'
    if pitch < -14:
        return 'CUI_XUONG_BAN'
    if pitch > 18:
        return 'NGUA_LEN_TREN'
    if ratio > .63:
        return 'LIEC_SANG_TRAI'
    if ratio < .37:
        return 'LIEC_SANG_PHAI'
    return 'BINH_THUONG'

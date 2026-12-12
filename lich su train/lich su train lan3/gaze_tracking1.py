"""
gaze_tracking.py - Gaze & Head Pose Tracking (bản sửa) cho giám sát thi trực tuyến

So với bản cũ:
  1. Tư thế đầu lấy từ ma trận biến đổi của FaceLandmarker (hết lỗi Pitch ~ +177 độ do solvePnP).
  2. Hướng mắt dùng blendshapes eyeLook* của MediaPipe (có cả trái/phải VÀ lên/xuống).
  3. Hiệu chỉnh 3 giây đầu: mọi giá trị tính theo độ lệch so với lúc nhìn thẳng.
  4. Gộp đầu + mắt thành một điểm lệch; RIÊNG đầu quay/ngẩng/cúi quá ngưỡng thì luôn báo, kể cả mắt vẫn nhìn màn hình.
  5. Làm mượt, bỏ frame chớp mắt, ngưỡng vào/ra khác nhau (hysteresis).

Cài đặt:  pip install mediapipe opencv-python numpy
Chạy:
  python gaze_tracking.py                      # giám sát bằng webcam
  python gaze_tracking.py --record data.csv    # ghi dữ liệu có hướng dẫn (9 bước x 10 giây)
  python gaze_tracking.py --tune data.csv      # đọc dữ liệu, gợi ý các hệ số SCALE bên dưới
Phím: Q thoát | C hiệu chỉnh lại | S chụp ảnh | R đặt lại bộ đếm
"""
import argparse
import csv
import math
import os
import sys
import time
from collections import deque
from datetime import datetime

import numpy as np

# =========================== THAM SỐ (chỉnh bằng --tune) ===========================
CAMERA_INDEX = 0
FRAME_WIDTH, FRAME_HEIGHT = 1280, 720

# "Một mình đại lượng này đạt giá trị này thì coi là nhìn ra ngoài" (độ lệch so với baseline).
YAW_SCALE = 20.0       # độ, quay đầu trái/phải
PITCH_SCALE = 15.0     # độ, ngẩng/cúi
EYE_H_SCALE = 0.35     # điểm blendshape 0..1, liếc trái/phải
EYE_V_SCALE = 0.30     # liếc lên/xuống (khó đo hơn nên đặt thấp hơn một chút; chỉnh bằng --tune)

ENTER_THR = 1.0        # điểm lệch (đã chuẩn hóa) > 1.0 -> vào trạng thái nhìn lệch
EXIT_THR = 0.8         # < 0.8 -> thoát (hysteresis, tránh nhấp nháy)
SMOOTH_N = 5           # trung bình trượt N frame
BLINK_THR = 0.5        # eyeBlink > 0.5 coi là đang chớp, giữ nguyên giá trị cũ
ALERT_DURATION_SECONDS = 2.0
CALIB_SECONDS = 3.0
ROLL_THRESHOLD_TILT = 25.0

SCREENSHOT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "screenshots_gaze")


# ============================ HÀM THUẦN (đã test) ============================
def pose_from_matrix(M):
    """Ma trận 4x4 (canonical face -> camera, hệ trục OpenGL: x phải, y lên, z hướng về camera)
    -> (yaw, pitch, roll) độ.  yaw>0: quay sang phải (theo ảnh đang hiển thị),
    pitch>0: cúi xuống, roll: nghiêng đầu.  Dấu nên kiểm tra bằng cách tự quay đầu thử (xem HUD)."""
    R = np.array(M, dtype=float)[:3, :3]
    R = R / np.maximum(np.linalg.norm(R, axis=0), 1e-9)   # bỏ hệ số scale
    yaw = math.degrees(math.atan2(-R[2, 0], math.hypot(R[0, 0], R[1, 0])))
    pitch = math.degrees(math.atan2(R[2, 1], R[2, 2]))
    roll = math.degrees(math.atan2(R[1, 0], R[0, 0]))
    return yaw, pitch, roll


def eye_from_blendshapes(scores):
    """scores: dict tên -> điểm 0..1.  Trả (eye_h, eye_v, blink).
    eye_h > 0: mắt liếc về bên PHẢI ảnh hiển thị.  eye_v > 0: mắt liếc LÊN.
    Lưu ý: model gọi mắt nằm bên phải ảnh là 'Left' (như ảnh bình thường), nên quy đổi như bên dưới."""
    g = lambda k: float(scores.get(k, 0.0))
    # mắt 'Left' (bên phải ảnh) nhìn ra ngoài = sang phải ảnh; mắt 'Right' (bên trái ảnh) nhìn vào trong = sang phải ảnh
    eye_h = ((g("eyeLookOutLeft") + g("eyeLookInRight")) - (g("eyeLookInLeft") + g("eyeLookOutRight"))) / 2
    eye_v = ((g("eyeLookUpLeft") + g("eyeLookUpRight")) - (g("eyeLookDownLeft") + g("eyeLookDownRight"))) / 2
    blink = (g("eyeBlinkLeft") + g("eyeBlinkRight")) / 2
    return eye_h, eye_v, blink


def gaze_score(feat, base):
    """Điểm lệch chuẩn hóa theo từng trục: |score| >= 1 nghĩa là lệch rõ rệt.
    Đầu và mắt CỘNG vào nhau (đầu quay phải + mắt liếc phải -> lệch nhiều hơn; mắt liếc ngược -> bù trừ)."""
    sx = (feat["yaw"] - base["yaw"]) / YAW_SCALE + (feat["eye_h"] - base["eye_h"]) / EYE_H_SCALE
    # pitch>0 là cúi; đổi sang "lên là dương" cho cùng chiều với eye_v
    sy = -(feat["pitch"] - base["pitch"]) / PITCH_SCALE + (feat["eye_v"] - base["eye_v"]) / EYE_V_SCALE
    return sx, sy


def head_score(feat, base):
    """Điểm lệch CHỈ của đầu (không cộng mắt). |score| >= 1: quay/ngẩng/cúi đầu rõ rệt -> luôn báo,
    kể cả khi mắt vẫn nhìn thẳng màn hình."""
    hx = (feat["yaw"] - base["yaw"]) / YAW_SCALE
    hy = -(feat["pitch"] - base["pitch"]) / PITCH_SCALE
    return hx, hy


def combined_score(feat, base):
    """Trả (sx, sy, magnitude). Báo lệch nếu điểm gộp đầu+mắt vượt ngưỡng HOẶC đầu một mình vượt ngưỡng.
    Khi đầu quyết định thì sx, sy lấy theo đầu để tên trạng thái đúng."""
    sx, sy = gaze_score(feat, base)
    hx, hy = head_score(feat, base)
    if max(abs(hx), abs(hy)) >= max(abs(sx), abs(sy)):
        sx, sy = hx, hy
    return sx, sy, max(abs(sx), abs(sy), abs(hx), abs(hy))


def classify(sx, sy):
    """Tên trạng thái theo trục lệch nhiều hơn."""
    if abs(sx) >= abs(sy):
        return "NHIN SANG PHAI" if sx > 0 else "NHIN SANG TRAI"
    return "NHIN LEN TREN" if sy > 0 else "NHIN XUONG DUOI"


class Smoother:
    def __init__(self, n=SMOOTH_N):
        self.b = {}
        self.n = n

    def push(self, key, v):
        d = self.b.setdefault(key, deque(maxlen=self.n))
        d.append(v)
        return float(np.mean(d))


class AwayState:
    """Ngưỡng vào/ra (hysteresis) + đếm thời gian lệch liên tục."""

    def __init__(self):
        self.away, self.since = False, None

    def update(self, t, magnitude):
        if self.away:
            if magnitude < EXIT_THR:
                self.away, self.since = False, None
        elif magnitude > ENTER_THR:
            self.away, self.since = True, t
        return self.away, (t - self.since if self.since is not None else 0.0)


class Calibrator:
    def __init__(self, seconds=CALIB_SECONDS):
        self.seconds, self.t0, self.buf = seconds, None, []

    def add(self, t, feat):
        if self.t0 is None:
            self.t0 = t
        if feat is not None and not feat["blink"]:
            self.buf.append(feat)
        return self.t0 is not None and t - self.t0 >= self.seconds and len(self.buf) >= 15

    def baseline(self):
        return {k: float(np.median([b[k] for b in self.buf])) for k in ("yaw", "pitch", "roll", "eye_h", "eye_v")}


# ============================ GỢI Ý NGƯỠNG TỪ DỮ LIỆU ============================
STEPS = [  # (nhãn, hướng dẫn)
    ("center", "Nhin THANG vao man hinh"),
    ("eye_left", "Giu DAU THANG, chi LIEC MAT sang TRAI"),
    ("eye_right", "Giu DAU THANG, chi LIEC MAT sang PHAI"),
    ("eye_up", "Giu DAU THANG, chi LIEC MAT LEN TREN"),
    ("eye_down", "Giu DAU THANG, chi LIEC MAT XUONG DUOI"),
    ("head_left", "QUAY DAU sang TRAI (mat van nhin ra ngoai)"),
    ("head_right", "QUAY DAU sang PHAI"),
    ("head_up", "NGAN DAU len"),
    ("head_down", "CUI DAU xuong"),
]


def suggest_scales(rows):
    """rows: list dict có label,yaw,pitch,eye_h,eye_v. Trả dict gợi ý + báo cáo (list str)."""
    def col(label, key):
        return np.array([r[key] for r in rows if r["label"] == label], dtype=float)

    c = {k: np.median(col("center", k)) for k in ("yaw", "pitch", "eye_h", "eye_v")}
    noise = {k: float(np.percentile(np.abs(col("center", k) - c[k]), 95)) for k in c}
    spec = [("YAW_SCALE", "yaw", ["head_left", "head_right"]), ("PITCH_SCALE", "pitch", ["head_up", "head_down"]),
            ("EYE_H_SCALE", "eye_h", ["eye_left", "eye_right"]), ("EYE_V_SCALE", "eye_v", ["eye_up", "eye_down"])]
    out, rep = {}, []
    for name, key, labels in spec:
        acts = [float(np.percentile(np.abs(col(l, key) - c[key]), 25)) for l in labels if len(col(l, key))]
        if not acts:
            rep.append(f"{name}: thieu du lieu")
            continue
        active = float(np.mean(acts))
        thr = (noise[key] + active) / 2
        out[name] = round(thr, 3)
        ok = "OK" if active > 1.5 * noise[key] else "KEM TACH BIET (tin hieu ~ nhieu), can anh sang/camera tot hon"
        rep.append(f"{name} = {out[name]}  (nhieu luc nhin thang p95={noise[key]:.3f}, luc lech p25={active:.3f}) -> {ok}")
    return out, rep


# ============================ CHẠY VỚI MEDIAPIPE ============================
class Tracker:
    def __init__(self):
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision
        import urllib.request
        self.mp = mp
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "face_landmarker.task")
        if not os.path.exists(path):
            print("Dang tai face_landmarker.task ...")
            urllib.request.urlretrieve(
                "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task",
                path)
        opts = vision.FaceLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_path=path),
            running_mode=vision.RunningMode.VIDEO, num_faces=1,
            output_face_blendshapes=True, output_facial_transformation_matrixes=True)
        self.lm = vision.FaceLandmarker.create_from_options(opts)
        self.t0 = time.time()

    def process(self, frame_bgr):
        import cv2
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        res = self.lm.detect_for_video(
            self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb), int((time.time() - self.t0) * 1000))
        if not res.face_landmarks or not res.facial_transformation_matrixes or not res.face_blendshapes:
            return None
        yaw, pitch, roll = pose_from_matrix(res.facial_transformation_matrixes[0])
        scores = {c.category_name: c.score for c in res.face_blendshapes[0]}
        eye_h, eye_v, blink = eye_from_blendshapes(scores)
        return dict(yaw=yaw, pitch=pitch, roll=roll, eye_h=eye_h, eye_v=eye_v, blink=blink > BLINK_THR,
                    lm=res.face_landmarks[0], R=np.array(res.facial_transformation_matrixes[0])[:3, :3])


def draw_hud(frame, info, feat, base, sx, sy, away, dur, fps, calibrating):
    import cv2
    h, w = frame.shape[:2]
    alarm = away and dur >= ALERT_DURATION_SECONDS
    head_col = (0, 0, 200) if alarm else ((0, 120, 220) if away else (20, 20, 20))
    cv2.rectangle(frame, (0, 0), (w, 55), head_col, -1)
    cv2.putText(frame, info, (20, 38), cv2.FONT_HERSHEY_DUPLEX, 0.85, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(frame, f"FPS: {int(fps)}", (w - 130, 38), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (200, 255, 200), 2)
    if alarm:
        cv2.rectangle(frame, (0, 0), (w, h), (0, 0, 240), 10)
    if feat is not None:
        lm = feat["lm"]
        for i in (468, 473):   # tâm tròng đen
            cv2.circle(frame, (int(lm[i].x * w), int(lm[i].y * h)), 3, (0, 255, 255), -1)
        nose = (int(lm[1].x * w), int(lm[1].y * h))
        R = feat["R"] / np.maximum(np.linalg.norm(feat["R"], axis=0), 1e-9)
        for col_i, color in ((0, (0, 0, 255)), (1, (0, 255, 0)), (2, (255, 0, 0))):   # x đỏ, y lục, z lam
            end = (int(nose[0] + R[0, col_i] * 90), int(nose[1] - R[1, col_i] * 90))
            cv2.line(frame, nose, end, color, 2)
    ov = frame.copy()
    cv2.rectangle(ov, (15, 70), (420, 250), (15, 15, 15), -1)
    cv2.addWeighted(ov, 0.75, frame, 0.25, 0, frame)
    lines = []
    if feat is not None:
        d = (lambda k: feat[k] - base[k]) if base else (lambda k: feat[k])
        lines = [f"Yaw  (trai/phai) : {d('yaw'):+6.1f} deg", f"Pitch(len/xuong)  : {-d('pitch'):+6.1f} deg",
                 f"Roll (nghieng)   : {d('roll'):+6.1f} deg", f"Mat ngang (phai+) : {d('eye_h'):+.2f}",
                 f"Mat doc   (len+)  : {d('eye_v'):+.2f}",
                 f"Diem lech x={sx:+.2f} y={sy:+.2f}  | lech lien tuc {dur:.1f}s/{ALERT_DURATION_SECONDS:.0f}s"]
    for i, ln in enumerate(lines):
        cv2.putText(frame, ln, (25, 95 + i * 26), cv2.FONT_HERSHEY_SIMPLEX, 0.52,
                    (0, 200, 255) if (i == 5 and away) else (255, 255, 255), 1, cv2.LINE_AA)
    cv2.rectangle(frame, (0, h - 35), (w, h), (20, 20, 20), -1)
    cv2.putText(frame, "Q: Thoat | C: Hieu chinh lai | S: Chup anh | R: Reset timer", (20, h - 11),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (180, 180, 180), 1, cv2.LINE_AA)


def run_monitor():
    import cv2
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    tr = Tracker()
    cap = cv2.VideoCapture(CAMERA_INDEX)
    if not cap.isOpened():
        sys.exit("Khong mo duoc webcam")
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, FRAME_WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, FRAME_HEIGHT)
    calib, base = Calibrator(), None
    sm, st = Smoother(), AwayState()
    prev, fps, saved = time.time(), 0.0, False
    last = None   # feat hợp lệ gần nhất (dùng khi đang chớp mắt)
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frame = cv2.flip(frame, 1)
        now = time.time()
        fps = 0.85 * fps + 0.15 / max(now - prev, 1e-6)
        prev = now
        feat = tr.process(frame)
        sx = sy = 0.0
        away, dur = False, 0.0
        if base is None:
            info = "HIEU CHINH: nhin thang vao giua man hinh..."
            if calib.add(now, feat):
                base = calib.baseline()
                print("Baseline:", {k: round(v, 2) for k, v in base.items()})
        elif feat is None:
            info, (away, dur) = "KHONG THAY KHUON MAT", (True, st.update(now, 99.0)[1])
        else:
            if feat["blink"] and last is not None:   # đang chớp: giữ mắt cũ, chỉ cập nhật đầu
                feat = dict(feat, eye_h=last["eye_h"], eye_v=last["eye_v"])
            last = feat
            feat_s = {k: sm.push(k, feat[k]) for k in ("yaw", "pitch", "roll", "eye_h", "eye_v")}
            sx, sy, mag = combined_score(feat_s, base)
            away, dur = st.update(now, mag)
            if abs(feat_s["roll"] - base["roll"]) > ROLL_THRESHOLD_TILT:
                away = True
            info = classify(sx, sy) if away else "BINH THUONG"
        if away and dur >= ALERT_DURATION_SECONDS and not saved:
            cv2.imwrite(os.path.join(SCREENSHOT_DIR, f"alert_{datetime.now():%Y%m%d_%H%M%S}.jpg"), frame)
            saved = True
        if not away:
            saved = False
        draw_hud(frame, info, feat, base, sx, sy, away, dur, fps, base is None)
        cv2.imshow("Gaze Tracking", frame)
        k = cv2.waitKey(1) & 0xFF
        if k in (ord("q"), 27):
            break
        if k == ord("c"):
            calib, base, sm, st = Calibrator(), None, Smoother(), AwayState()
        if k == ord("s"):
            cv2.imwrite(os.path.join(SCREENSHOT_DIR, f"manual_{datetime.now():%Y%m%d_%H%M%S}.jpg"), frame)
        if k == ord("r"):
            st = AwayState()
    cap.release()
    cv2.destroyAllWindows()


def run_record(out_csv, seconds=10):
    import cv2
    tr = Tracker()
    cap = cv2.VideoCapture(CAMERA_INDEX)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, FRAME_WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, FRAME_HEIGHT)
    rows = []
    for label, text in STEPS:
        t_end = time.time() + 3 + seconds    # 3 giây chuẩn bị + N giây ghi
        t_rec = t_end - seconds
        while time.time() < t_end:
            ok, frame = cap.read()
            if not ok:
                break
            frame = cv2.flip(frame, 1)
            feat = tr.process(frame)
            recording = time.time() >= t_rec
            if recording and feat is not None and not feat["blink"]:
                rows.append(dict(label=label, **{k: feat[k] for k in ("yaw", "pitch", "roll", "eye_h", "eye_v")}))
            msg = ("GHI: " if recording else "CHUAN BI: ") + text
            cv2.putText(frame, msg, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255) if recording else (0, 200, 255), 2)
            cv2.imshow("Record", frame)
            if cv2.waitKey(1) & 0xFF == ord("q"):
                t_end = 0
    cap.release()
    cv2.destroyAllWindows()
    with open(out_csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["label", "yaw", "pitch", "roll", "eye_h", "eye_v"])
        w.writeheader()
        w.writerows(rows)
    print(f"Da ghi {len(rows)} dong vao {out_csv}. Chay: python gaze_tracking.py --tune {out_csv}")


def run_tune(csv_path):
    rows = [{k: (v if k == "label" else float(v)) for k, v in r.items()} for r in csv.DictReader(open(csv_path))]
    out, rep = suggest_scales(rows)
    print("\n".join(rep))
    print("\nDan vao dau file:")
    for k, v in out.items():
        print(f"{k} = {v}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--record")
    ap.add_argument("--tune")
    a = ap.parse_args()
    if a.record:
        run_record(a.record)
    elif a.tune:
        run_tune(a.tune)
    else:
        run_monitor()
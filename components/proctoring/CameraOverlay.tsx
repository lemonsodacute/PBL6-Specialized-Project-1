'use client';

import { useEffect, useState, type MutableRefObject } from 'react';

import { createPortal } from 'react-dom';
import styles from './StudentWarnings.module.css';
import { FaceFrame, faceHint, type FacePreview } from './FaceFrame';

const classes = [
  ['Người', '#59d7ff'], ['Sách', '#ffb75b'], ['Điện thoại', '#ff90a5'],
  ['Laptop', '#c8afff'], ['Tai nghe', '#8cf8a6'], ['Đồng hồ thông minh', '#ffdf59'], ['Chưa rõ vật dụng', '#ffdf59'],
] as const;
const directions: Record<string, string> = {
  HEAD_LEFT: 'Đầu quay trái', HEAD_RIGHT: 'Đầu quay phải', HEAD_UP: 'Đầu ngẩng lên', HEAD_DOWN: 'Đầu cúi xuống',
  HEAD_TILT_LEFT: 'Đầu nghiêng trái', HEAD_TILT_RIGHT: 'Đầu nghiêng phải', HEAD_NEUTRAL: 'Đầu thẳng',
  GAZE_LEFT: 'Mắt liếc trái', GAZE_RIGHT: 'Mắt liếc phải', GAZE_UP: 'Mắt nhìn lên', GAZE_DOWN: 'Mắt nhìn xuống', GAZE_CENTER: 'Mắt ở giữa',
};
type Box = { class_id: number; bbox: [number, number, number, number] };
type Update = { reminders?: string[]; initializing?: boolean; boxes?: Box[]; raw_boxes?: Box[]; head?: string; eyes?: string; face?: FacePreview | null };
export type PreviewSink = MutableRefObject<((update: Update | null, ratio: number) => void) | null>;

function validBox(box: Box) {
  return Number.isInteger(box?.class_id) && !!classes[box.class_id] && Array.isArray(box.bbox)
    && box.bbox.length === 4 && box.bbox.every(v => Number.isFinite(v) && v >= 0 && v <= 1)
    && box.bbox[0] < box.bbox[2] && box.bbox[1] < box.bbox[3];
}

// The video uses object-fit:contain. Use the same centered, uncropped rectangle.
function placeBoxes(boxes: Box[], ratio: number) {
  const width = Math.min(256, 144 * ratio), height = width / ratio;
  const labels: { x: number; y: number; w: number }[] = [];
  return boxes.map(({ class_id, bbox: [x1, y1, x2, y2] }) => {
    const [name, color] = classes[class_id];
    const x = (256 - width) / 2 + x1 * width, y = (144 - height) / 2 + y1 * height;
    const w = (x2 - x1) * width, h = (y2 - y1) * height;
    const labelWidth = name.length * 5.7 + 10;
    const lx = Math.min(x, 256 - labelWidth);
    const ly = [y - 15, y + h + 1, y + 1, y + h - 15].find(top =>
      top >= 0 && top <= 130 && !labels.some(l => lx < l.x + l.w && lx + labelWidth > l.x && Math.abs(top - l.y) < 14)
    ) ?? Math.max(0, y - 15);
    labels.push({ x: lx, y: ly, w: labelWidth });
    return { name, color, x, y, w, h, lx, ly, labelWidth };
  });
}

export function CameraOverlay({ sink, collapsed }: { sink: PreviewSink; collapsed: boolean }) {
  const [frame, setFrame] = useState<{ normal: Box[]; raw?: Box[]; ratio: number } | null>(null);
  const [canInspect, setCanInspect] = useState(false);
  const [inspect, setInspect] = useState(false);
  const boxes = frame ? placeBoxes(inspect && frame.raw ? frame.raw : frame.normal, frame.ratio) : [];
  const [gaze, setGaze] = useState<{ update: Update; ratio: number } | null>(null);
  const { face, head, eyes } = gaze?.update ?? {};
  const hint = faceHint(face);
  const centered = head === 'HEAD_NEUTRAL' && eyes === 'GAZE_CENTER';
  const away = [head, eyes].some(key => key && Object.hasOwn(directions, key) && key !== 'HEAD_NEUTRAL' && key !== 'GAZE_CENTER');
  const tone = hint ? 'lost' : centered ? 'center' : away ? 'away' : 'waiting';
  const direction = [head, eyes].map(key => key && Object.hasOwn(directions, key) ? directions[key] : '').filter(Boolean).join(' · ');
  const [reminders, setReminders] = useState<string[]>([]);
  const item = ['handheld', 'phone', 'book', 'headphone'].some(key => reminders.includes(key));
  const prompt = [
    reminders.includes('people') && 'Có nhiều người trong khung hình. Chỉ giữ một người trước camera.',
    reminders.includes('handheld') && 'Camera nghi có sách hoặc điện thoại.',
    reminders.includes('phone') && 'Camera nghi có điện thoại.',
    reminders.includes('book') && 'Camera nghi có sách.',
    reminders.includes('headphone') && 'Camera nghi có tai nghe.',
  ].filter(Boolean).join(' ');
  // This immediate prompt never takes focus or records an incident.
  const reminder = prompt && item ? createPortal(
    <div className={styles.livePrompt} role="alert" data-testid="camera-live-prompt">
      <strong>{prompt}</strong> Hãy cất vật dụng không được phép sử dụng.
    </div>, document.fullscreenElement ?? document.body)
    : prompt ? <div className="camera-direction" data-tone="lost" role="alert">{prompt}</div> : null;
  const reading = hint && direction && (face?.status === 'eyes' || face?.status === 'out_of_frame') ? direction + ' · ' + (face.status === 'eyes' ? 'Chưa thấy rõ mắt' : hint)
    : hint || direction || (gaze?.update.initializing ? 'Đang lấy mốc nhìn thẳng…' : 'Đang đo hướng nhìn…');
  const [tracking, setTracking] = useState(false);
  // Keep high-frequency camera updates local to this component. Providers
  // sample at different intervals, so a skipped sample must not erase the other.
  useEffect(() => {
    let boxTimer: number, gazeTimer: number, promptTimer: number;
    sink.current = (update, ratio) => {
      if (!update || Array.isArray(update.boxes)) {
        window.clearTimeout(boxTimer);
        const raw = Array.isArray(update?.raw_boxes) ? update.raw_boxes.slice(0, 32).filter(validBox) : undefined;
        setCanInspect(Boolean(raw));
        if (!update || update.reminders?.length) {
          window.clearTimeout(promptTimer);
          setReminders(update?.reminders ?? []);
          if (update) promptTimer = window.setTimeout(() => setReminders([]), 1250);
        }
        setFrame(update ? { normal: (update.boxes ?? []).slice(0, 32).filter(validBox), raw, ratio } : null);
        boxTimer = window.setTimeout(() => { setFrame(null); setReminders([]); }, 2300);
      }
      if (!update || update.head || update.eyes || 'face' in update) {
        window.clearTimeout(gazeTimer);
        setTracking(Boolean(update));
        setGaze(update ? { update, ratio } : null);
        gazeTimer = window.setTimeout(() => { setGaze(null); setTracking(false); }, 2300);
      }
    };
    return () => { sink.current = null; window.clearTimeout(promptTimer); window.clearTimeout(boxTimer); window.clearTimeout(gazeTimer); };
  }, [sink]);

  if (collapsed) {
    if (reminder) return reminder;
    return hint && face?.status !== 'eyes'
      ? <div className="camera-direction" data-tone="lost" role="status">{hint}</div> : null;
  }
  return <>
    <svg className="camera-boxes" viewBox="0 0 256 144" preserveAspectRatio="none" role="img" aria-label="Vật thể nhận diện trực tiếp">
      {boxes.map(({ x, y, w, h, color }, i) =>
        <rect key={i} x={x} y={y} width={w} height={h} fill="none" stroke={color} strokeWidth="1.6" />)}
      {gaze && <FaceFrame face={face} ratio={gaze.ratio} tone={tone} />}
      {boxes.map(({ name, color, lx, ly, labelWidth }, i) => <g key={i} transform={`translate(${lx} ${ly})`}>
        <rect width={labelWidth} height="14" rx="2" fill={color} />
        <text x={labelWidth / 2} y="10.6" textAnchor="middle" fontSize="10" fontWeight="700" fill="#081928">{name}</text>
      </g>)}
    </svg>
    <div className="camera-readout">
      {reminder}
      {tracking && <div className="camera-direction" data-tone={tone} aria-label="Hướng hiện tại">{reading}</div>}
      {canInspect && <label title="Xem cả các nhận diện chưa đủ điều kiện cảnh báo">
        <input type="checkbox" checked={inspect} onChange={event => setInspect(event.target.checked)} />
        Xem khung YOLO gốc
      </label>}
    </div>
  </>;
}

export type FacePreview = {
  bbox: [number, number, number, number] | null;
  status: 'detected' | 'missing' | 'multiple_faces' | 'out_of_frame' | 'landmarks' | 'pose' | 'eyes';
};

const hints = {
  missing: 'Không thấy mặt. Hãy trở lại khung hình.',
  multiple_faces: 'Chỉ giữ một khuôn mặt trong khung hình.',
  out_of_frame: 'Mặt ngoài khung. Hãy lùi lại để thấy cả trán và cằm.',
  landmarks: 'Chưa thấy rõ mặt. Hãy nhìn vào camera.',
  pose: 'Chưa đo được hướng đầu. Hãy quay về giữa.',
  eyes: 'Chưa thấy rõ mắt. Nếu kính bị lóa, hãy chỉnh góc màn hình.',
  detected: '',
};
export function faceHint(face?: FacePreview | null) {
  return face && Object.hasOwn(hints, face.status) ? hints[face.status] : '';
}

type Tone = 'center' | 'away' | 'lost' | 'waiting';
const stroke: Record<Tone, string> = { center: '#4ade80', away: '#ffcd44', lost: '#ff596b', waiting: '#e2e8f0' };

// Both previews use object-fit:contain within a 16:9 stage. Keep the rectangle
// in camera coordinates even on portrait or 4:3 streams.
export function FaceFrame({ face, ratio, tone }: { face?: FacePreview | null; ratio: number; tone: Tone }) {
  const box = face?.bbox;
  if (!Array.isArray(box) || box.length !== 4 || !box.every(n => Number.isFinite(n) && n >= 0 && n <= 1)
    || box[0] >= box[2] || box[1] >= box[3] || !Number.isFinite(ratio) || ratio <= 0) return null;
  const width = Math.min(256, 144 * ratio), height = width / ratio;
  return <rect aria-label="Khung khuôn mặt" className="face-frame" data-tone={tone}
    x={(256 - width) / 2 + box[0] * width} y={(144 - height) / 2 + box[1] * height}
    width={(box[2] - box[0]) * width} height={(box[3] - box[1]) * height}
    fill="none" rx="4" stroke={stroke[tone]} strokeWidth="2" vectorEffect="non-scaling-stroke" />;
}

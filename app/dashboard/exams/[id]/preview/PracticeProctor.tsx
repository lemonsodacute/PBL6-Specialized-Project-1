'use client';

import { useEffect, useRef, useState } from 'react';
import { ScanFace, Smartphone, Upload } from 'lucide-react';
import { Button } from '@/components/ui';
import { getSessionToken } from '@/lib/api';
import { drawPhone } from './practiceSample';
import styles from './practiceProctor.module.css';

type Box = [number, number, number, number];
type Detection = {class_name: string; bbox: Box; confidence: number};
type Observation = {
  objects: Detection[] | null;
  face: {detected: boolean; box?: Box; quality?: string; yaw?: number; pitch?: number} | null;
  ms: number;
};
type Source = {kind: 'sample'} | {kind: 'photo' | 'video'; file: File};
const names: Record<string, string> = {
  'cell phone': 'Điện thoại', book: 'Sách', laptop: 'Laptop', headphone: 'Tai nghe',
  smartwatch: 'Đồng hồ thông minh', person: 'Người',
};
const formatTime = (seconds: number) => Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2, '0');

function observations(result: Observation) {
  const alerts: string[] = [];
  const people = result.objects?.filter(o => o.class_name === 'person').length ?? 0;
  if (result.face?.quality === 'multiple_faces') alerts.push('Nhiều khuôn mặt');
  else if (result.face?.detected === false) alerts.push('Không thấy khuôn mặt');
  if (people > 1) alerts.push('Nhiều người');
  for (const item of result.objects ?? []) {
    if (item.class_name !== 'person') alerts.push(names[item.class_name] ?? item.class_name);
  }
  return [...new Set(alerts)];
}

function Outline({box, face = false}: {box: Box; face?: boolean}) {
  const [x, y, right, bottom] = box;
  return <rect x={x * 100} y={y * 100} width={(right-x)*100} height={(bottom-y)*100}
    fill="none" stroke={face ? '#61f4cb' : '#ffcd44'} strokeWidth={2} vectorEffect="non-scaling-stroke" />;
}

async function analyze(canvas: HTMLCanvasElement, signal: AbortSignal) {
  const frame = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/jpeg', .92));
  if (!frame) throw Error('Không đọc được khung hình.');
  const token = getSessionToken();
  const response = await fetch('/api/practice-proctor', {
    method: 'POST', body: frame, signal, cache: 'no-store', redirect: 'error',
    headers: token ? {Authorization: 'Bearer ' + token} : {},
  });
  if (response.status === 401 || response.status === 403) throw Error('Hãy đăng nhập lại bằng tài khoản giáo viên hoặc quản trị viên.');
  if (response.status === 429) throw Error('AI Worker đang bận. Hãy thử lại.');
  if (!response.ok) throw Error('Không phân tích được ảnh. Kiểm tra API và AI Worker.');
  return await response.json() as Observation;
}

export function PracticeProctor({finished}: {finished: boolean}) {
  const [source, setSource] = useState<Source | null>(null);
  const [result, setResult] = useState<Observation | null>(null);
  const [history, setHistory] = useState<{time: number; text: string}[]>([]);
  const [error, setError] = useState('');
  const [frames, setFrames] = useState(0);
  const file = useRef<HTMLInputElement>(null);
  const screen = useRef<HTMLCanvasElement>(null);
  const movie = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    if (!source || finished) return;
    const controller = new AbortController();
    const canvas = screen.current!;
    const video = movie.current;
    const url = source.kind === 'sample' ? null : URL.createObjectURL(source.file);
    let timer: number | undefined;
    let lastTime = -1;
    let previous = '';
    setError(''); setHistory([]); setFrames(0); setResult(null);
    const reportError = (message: string) => {
      if (controller.signal.aborted) return;
      setError(message); setResult(null);
      video?.pause();
    };
    function draw(input: HTMLImageElement | HTMLVideoElement, width: number, height: number) {
      const scale = Math.min(1, 800 / Math.max(width, height));
      canvas.width = Math.max(1, Math.round(width * scale));
      canvas.height = Math.max(1, Math.round(height * scale));
      canvas.getContext('2d')!.drawImage(input, 0, 0, canvas.width, canvas.height);
    }
    async function sample() {
      if (controller.signal.aborted) return;
      try {
        const time = video?.currentTime ?? 0;
        if (video && (video.readyState < 2 || time === lastTime)) {
          timer = window.setTimeout(sample, 300);
          return;
        }
        if (video) draw(video, video.videoWidth, video.videoHeight);
        lastTime = time;
        const next = await analyze(canvas, controller.signal);
        if (controller.signal.aborted) return;
        setResult(next);
        setFrames(value => value + 1);
        const text = observations(next).join(' · ');
        if (text && text !== previous) setHistory(items => [{time, text}, ...items].slice(0, 12));
        previous = text;
        if (video) timer = window.setTimeout(sample, 480);
      } catch (cause) {
        reportError(cause instanceof Error && !(cause instanceof TypeError) ? cause.message : 'Mất kết nối tới AI Worker.');
      }
    }
    const image = new Image();
    if (source.kind === 'sample') {
      drawPhone(canvas);
      void sample();
    } else if (source.kind === 'photo') {
      image.onload = () => {
        draw(image, image.naturalWidth, image.naturalHeight);
        void sample();
      };
      image.onerror = () => reportError('Ảnh không đọc được. Hãy chọn JPEG hoặc PNG.');
      image.src = url!;
    } else if (video) {
      video.onerror = () => reportError('Không mở được video. Hãy chọn MP4 hoặc WebM.');
      video.src = url!;
      void video.play().catch(() => { /* Native controls allow manual playback. */ });
      void sample();
    }
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      image.onload = image.onerror = null;
      if (video) { video.onerror = null; video.pause(); video.removeAttribute('src'); video.load(); }
      if (url) URL.revokeObjectURL(url);
    };
  }, [source, finished]);

  if (finished && !frames) return null;
  const face = result?.face;
  const objects = result?.objects;
  const alerts = result ? observations(result) : [];
  return <aside className={styles.panel} aria-label="Thử AI Proctor">
    <div className={styles.title}><ScanFace size={20} aria-hidden="true" /><h2>AI Proctor</h2></div>
    {!finished && <>
      {!source && <p>Không cần webcam. Chọn ảnh hoặc video để AI phân tích ngay trong lúc làm bài.</p>}
      <div className={styles.actions}>
        <Button size="sm" variant="outline" onClick={() => setSource({kind:'sample'})}><Smartphone size={16} aria-hidden="true" />Thử ảnh điện thoại</Button>
        <Button size="sm" onClick={() => file.current?.click()}><Upload size={16} aria-hidden="true" />Chọn video hoặc ảnh</Button>
        <input ref={file} type="file" hidden accept="video/mp4,video/webm,video/quicktime,image/jpeg,image/png,image/webp"
          onChange={event => {
            const selected = event.target.files?.[0];
            if (selected) setSource({kind: selected.type.startsWith('video/') ? 'video' : 'photo', file:selected});
            event.target.value = '';
          }} />
      </div>
      {source && <>
        <div className={styles.stage}>
          <canvas ref={screen} hidden={source.kind === 'video'} aria-label="Ảnh đầu vào AI" />
          {source.kind === 'video' && <video ref={movie} controls muted playsInline aria-label="Video làm thử" />}
          {result && <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
            {objects?.map((item,i) => <Outline key={i} box={item.bbox} />)}
            {face?.box && <Outline face box={face.box} />}
          </svg>}
        </div>
        <div className={styles.source}>
          <span>{source.kind === 'sample' ? 'Ảnh minh họa' : source.file.name}</span>
          <button type="button" onClick={() => { setSource(null); setResult(null); setError(''); setFrames(0); setHistory([]); }}>Dừng</button>
        </div>
        {error ? <div role="alert">{error} <button type="button" onClick={() => setSource({...source})}>Thử lại</button></div>
          : !result ? <p role="status">Đang phân tích…</p> : <>
            <div className={alerts.length ? styles.warning : styles.neutral} role="status">
              {alerts.join(' · ') || (!face || !objects ? 'Thiếu dữ liệu AI' : 'Chưa thấy cảnh báo')}
            </div>
            <div className={styles.stats}>
              <span>YOLO</span><strong>{!objects ? 'Không khả dụng' : objects.length ? objects.map(item =>
                (names[item.class_name] ?? item.class_name) + ' ' + Math.round(item.confidence * 100) + '%').join(', ') : 'Không phát hiện vật thể'}</strong>
              <span>MediaPipe</span><strong>{!face ? 'Không khả dụng' : face.quality === 'multiple_faces' ? 'Nhiều khuôn mặt' :
                !face.detected ? 'Không thấy khuôn mặt' : face.quality ? 'Mặt chưa rõ' : 'Đã thấy khuôn mặt'}</strong>
              {face?.yaw != null && face.pitch != null && <><span>Quay / cúi</span><strong>{Math.round(face.yaw)}° / {Math.round(face.pitch)}°</strong></>}
            </div>
          </>}
      </>}
    </>}
    {!!frames && <p>{frames} khung hình{!finished && result && ' · ' + result.ms + ' ms/khung gần nhất'}</p>}
    {!!history.length && (finished || source?.kind === 'video') && <div className={styles.log}>
      <strong>Ghi nhận gần đây</strong>
      {history.map((item,i) => <div key={i}><time>{formatTime(item.time)}</time><span>{item.text}</span></div>)}
    </div>}
    <p>Phân tích trên máy này. Tín hiệu thử không tính lỗi hay khóa bài.</p>
  </aside>;
}

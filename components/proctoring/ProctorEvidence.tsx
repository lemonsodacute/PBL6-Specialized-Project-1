'use client';
import { useEffect, useState } from 'react';
import Image from 'next/image';
import { Button, LoadingSkeleton } from '@/components/ui';
import { eventDate, proctorApi, type ProctorEvent } from '@/lib/proctoring';
import styles from './ProctorConsole.module.css';

const directionNames: Record<string, string> = {
  LIEC_SANG_TRAI: 'Liếc mắt sang trái', LIEC_SANG_PHAI: 'Liếc mắt sang phải',
  LIEC_LEN_TREN: 'Nhìn lên trên', LIEC_XUONG_DUOI: 'Nhìn xuống dưới',
  QUAY_SANG_TRAI: 'Quay đầu sang trái', QUAY_SANG_PHAI: 'Quay đầu sang phải',
  CUI_XUONG_BAN: 'Cúi đầu xuống', NGUA_LEN_TREN: 'Ngẩng đầu lên',
  NGHIENG_TRAI: 'Nghiêng đầu sang trái', NGHIENG_PHAI: 'Nghiêng đầu sang phải',
  KHONG_THAY_MAT: 'Không phát hiện khuôn mặt',
};

export function ProctorEvidence({ event }: { event: ProctorEvent }) {
  const samples = event.evidence?.snapshots ?? [];
  const [index, setIndex] = useState(0), [retry, setRetry] = useState(0), [boxes, setBoxes] = useState(true);
  const [preview, setPreview] = useState({ key: '', url: '' }), [failed, setFailed] = useState('');
  const sample = samples[Math.min(index, Math.max(0, samples.length - 1))];
  const key = `${event.id}:${sample?.id ?? 'legacy'}`;
  useEffect(() => {
    if (!event.has_snapshot) return;
    const controller = new AbortController(); let url = '';
    setFailed('');
    setPreview({ key: '', url: '' });
    void proctorApi.evidence(event.id, controller.signal, sample?.id).then(blob => {
      if (controller.signal.aborted) return;
      url = URL.createObjectURL(blob); setPreview({ key, url });
    }).catch(() => { if (!controller.signal.aborted) setFailed(key); });
    return () => { controller.abort(); if (url) URL.revokeObjectURL(url); };
  }, [event.id, event.has_snapshot, sample?.id, key, retry]);
  if (!event.has_snapshot) return <section><h3>Bằng chứng</h3>
    <p className={styles.muted}>{['BROWSER', 'TAB_SWITCH'].includes(event.source)
      ? 'Đây là nhật ký thao tác trình duyệt, không có ảnh camera đi kèm.'
      : 'Sự kiện này chưa có ảnh được lưu hoặc ảnh đã hết thời hạn lưu. Không thể khôi phục ảnh từ mô tả cảnh báo.'}</p>
    <p className={styles.disclaimer}>Cần đối chiếu thêm dòng thời gian, bản ghi hoặc quan sát của giám thị trước khi xác nhận vi phạm.</p>
  </section>;
  return <section aria-label="Ảnh bằng chứng" className={styles.evidenceSection}>
    <h3>Ảnh bằng chứng</h3>
    <p className={styles.muted}>Ảnh tại thời điểm quan sát, chỉ giáo viên phụ trách và quản trị viên được xem.</p>
    {failed === key ? <div role="alert">Không tải được ảnh hoặc ảnh không còn được lưu.
      <Button variant="outline" onClick={() => setRetry(value => value + 1)}>Thử tải ảnh lại</Button></div>
      : preview.key !== key ? <LoadingSkeleton rows={3} /> : <>
        <div className={styles.evidenceStage}>
          <Image src={preview.url} width={sample?.width ?? 640} height={sample?.height ?? 480} unoptimized onError={() => setFailed(key)}
            alt={`Ảnh bằng chứng: ${event.message || event.event_type}${sample ? `, ${eventDate(sample.timestamp)}` : ''}`} />
          {boxes && !!sample?.bounding_boxes.length && <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-label="Vùng AI phát hiện" role="img">
            {sample.bounding_boxes.map(([x1, y1, x2, y2], i) => <rect key={i} x={x1*100} y={y1*100} width={(x2-x1)*100} height={(y2-y1)*100} vectorEffect="non-scaling-stroke" />)}
          </svg>}
        </div>
        <a className={styles.timelineLink} href={preview.url} target="_blank" rel="noreferrer">Mở ảnh kích thước đầy đủ</a>
      </>}
    {sample && <div aria-live="polite" aria-atomic="true"><strong>Ảnh {Math.min(index + 1, samples.length)}/{samples.length}</strong>
      <p>Chụp lúc {eventDate(sample.timestamp)}</p>
      {!!sample.directions.length && <p>{sample.directions.map(label => directionNames[label]).filter(Boolean).join(' · ')}</p>}
    </div>}
    {samples.length > 1 && <div className={styles.detailActions}>
      <Button variant="outline" disabled={index === 0} onClick={() => setIndex(value => value - 1)}>Ảnh trước</Button>
      <Button variant="outline" disabled={index >= samples.length - 1} onClick={() => setIndex(value => value + 1)}>Ảnh tiếp</Button>
    </div>}
    {!!sample?.bounding_boxes.length && <label className={styles.evidenceToggle}><input type="checkbox" checked={boxes} onChange={e => setBoxes(e.target.checked)} />Hiển thị vùng AI đánh dấu</label>}
    <p className={styles.disclaimer}>Đây là các ảnh đại diện, không phải video toàn bộ hành vi. Ảnh và mức tin cậy của AI hỗ trợ xem xét; quyết định thuộc về giám thị.</p>
  </section>;
}

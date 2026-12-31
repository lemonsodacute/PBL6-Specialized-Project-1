import { expect, test, type Page, type Route, type WebSocketRoute } from '@playwright/test';
import { uiSession } from './ui-fixtures';

test.use({ launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] } });
declare global {
  interface Window {
    monitorTrackAudit: MediaStreamTrack[];
    examMediaAudit: { tracks: MediaStreamTrack[]; requests: MediaStreamConstraints[]; denied: string; wait: boolean; release: (() => void) | null;
      permissions: { camera: PermissionState; microphone: PermissionState }; permissionTargets: { camera: EventTarget; microphone: EventTarget } };
  }
}
const attemptId = 'attempt-ux', examId = 'exam-ux';
const attemptPath = `/student/attempts/${attemptId}`, resultPath = `${attemptPath}/result`;
async function respond(route: Route, json: unknown, status = 200) {
  const headers = { 'access-control-allow-origin': route.request().headers().origin ?? 'http://localhost:3100', 'access-control-allow-credentials': 'true', 'access-control-allow-headers': 'authorization,content-type,x-proctor-trace', 'access-control-allow-methods': 'GET,POST,PUT,DELETE,OPTIONS' };
  return route.fulfill({ status: route.request().method() === 'OPTIONS' ? 204 : status, headers, ...(route.request().method() === 'OPTIONS' ? {} : { json }) });
}

async function setup(page: Page, devices = true, requireFullscreen = false) {
  await uiSession(page);
  await page.routeWebSocket('**/api/v1/ws/call/**', () => {});
  const questions = [0, 1].map(index => ({ id: `question-${index}`, content: `Câu hỏi ${index + 1}`, type: 'mcq_single', options_json: { options: ['A', 'B'] }, default_points: 1, topic: 'HTML' }));
  const state = { status: 'in_progress', submits: 0, submitStatus: 200, submitCode: '', calls: [] as { path: string; method: string }[], answers: [] as { question_id: string; answer_content: string }[], submitGate: null as Promise<void> | null, saveGate: null as Promise<void> | null, locked: false, deadline: new Date(Date.now() + 3_600_000).toISOString(),
    requireCamera: devices, requireMic: devices, requireFullscreen, entryVerified: true, entryChecks: 0, starts: [] as Record<string, unknown>[], violations: [] as string[] };
  const attempt = () => ({ id: attemptId, exam_id: examId, status: state.status, remaining_seconds: 3600, started_at: new Date().toISOString(), server_deadline_at: state.deadline, questions, answers: state.answers });
  await page.route('**/api/v1/identity/exams/exam-ux/verify-entry', route => {
    if (route.request().method() !== 'OPTIONS') state.entryChecks++;
    return respond(route, { data: { id: 'entry-ux', prepare_gaze: state.requireCamera, verified: state.entryVerified, status: state.entryVerified ? 'verified' : 'rejected', threshold: .363 } });
  });
  await page.route('**/api/v1/attempts', route => {
    if (route.request().method() !== 'OPTIONS') state.starts.push(route.request().postDataJSON());
    return respond(route, { data: attempt() });
  });
  await page.route('**/api/v1/exams/exam-ux', route => respond(route, { data: { id: examId, title: 'Bài thi kiểm tra trải nghiệm', duration_minutes: 60, require_camera: state.requireCamera, require_mic: state.requireMic, require_fullscreen: state.requireFullscreen } }));
  await page.route('**/api/v1/attempts/attempt-ux**', async route => {
    const path = new URL(route.request().url()).pathname, method = route.request().method();
    if (method === 'OPTIONS') return respond(route, {});
    state.calls.push({ path, method });
    if (path.endsWith('/submit')) {
      state.submits++; if (state.submitGate) await state.submitGate;
      if (state.submitStatus !== 200) return respond(route, { error: { code: state.submitCode, message: 'Internal error must not reach UI' } }, state.submitStatus);
      state.status = 'submitted'; return respond(route, { data: attempt() });
    }
    if (path.endsWith('/answers')) {
      if (state.saveGate) await state.saveGate;
      state.answers.push(route.request().postDataJSON()); return respond(route, { data: { saved_at: new Date().toISOString() } });
    }
    if (path.endsWith('/violations')) { state.violations.push(route.request().postDataJSON().type); return respond(route, { data: { locked: state.locked } }); }
    if (path.endsWith('/result')) {
      if (state.status === 'in_progress') return respond(route, { error: { code: 'ATTEMPT_NOT_SUBMITTED', message: 'Not submitted' } }, 409);
      return respond(route, { data: { id: attemptId, exam_id: examId, exam_title: 'Bài thi kiểm tra trải nghiệm', status: state.status, score: 1, max_score: 2, submitted_at: new Date().toISOString(), started_at: new Date().toISOString(), show_answers: false,
        questions: questions.map((question, index) => ({ ...question, question_id: question.id, order_index: index, student_answer: index ? null : 'A', is_correct: !index, points_awarded: index ? 0 : 1, points: 1, explanation: null })) } });
    }
    return respond(route, { data: attempt() });
  });
  await page.route('**/api/v1/proctoring/**', route => respond(route, { data: route.request().url().endsWith('/warnings') ? [] : {} }));
  await page.route('**/api/v1/proctoring/entry/entry-ux/gaze/frame', route => respond(route, {
    data: { status: 'READY', valid_frames: 15, required_frames: 15 },
  }));
  await page.addInitScript(() => {
    const saved = JSON.parse(sessionStorage.getItem('fixture-device-grants') || '{}');
    window.examMediaAudit = { tracks: [], requests: [], denied: sessionStorage.getItem('fixture-device-denied') || '', wait: false, release: null,
      permissions: { camera: saved.camera || 'prompt', microphone: saved.microphone || 'prompt' },
      permissionTargets: { camera: new EventTarget(), microphone: new EventTarget() } };
    const originalQuery = navigator.permissions.query.bind(navigator.permissions);
    navigator.permissions.query = async descriptor => {
      if (!['camera', 'microphone'].includes(descriptor.name)) return originalQuery(descriptor);
      const kind = descriptor.name as 'camera' | 'microphone', target = window.examMediaAudit.permissionTargets[kind];
      Object.defineProperty(target, 'state', { configurable: true, get: () => window.examMediaAudit.denied === (kind === 'camera' ? 'video' : 'audio') ? 'denied' : window.examMediaAudit.permissions[kind] });
      return target as PermissionStatus;
    };
    // Use real MediaStreamTracks with deterministic sources: Chrome's native fake
    // camera can disconnect intermittently on Windows, independent of the UI.
    const videoSource = () => {
      const canvas = Object.assign(document.createElement('canvas'), { width: 640, height: 480 });
      const context = canvas.getContext('2d')!;
      const stream = canvas.captureStream(10);
      const draw = () => { context.fillStyle = sessionStorage.getItem('qa-plain') === '1' ? '#727272' : '#243746'; context.fillRect(0, 0, 640, 480); };
      draw(); const timer = setInterval(draw, 100);
      const [track] = stream.getVideoTracks(), stop = track.stop.bind(track);
      track.stop = () => { clearInterval(timer); stop(); };
      return stream;
    };
    const audioSource = () => {
      const context = new AudioContext(), stream = context.createMediaStreamDestination().stream;
      const [track] = stream.getAudioTracks(), stop = track.stop.bind(track);
      track.stop = () => { stop(); if (context.state !== 'closed') void context.close().catch(() => undefined); };
      return stream;
    };
    navigator.mediaDevices.getUserMedia = async (constraints = {}) => {
      const audit = window.examMediaAudit; audit.requests.push(constraints);
      const kind = constraints.video ? 'video' : 'audio';
      if (audit.denied === kind) throw new DOMException('Synthetic technical getUserMedia error', 'NotAllowedError');
      const stream = kind === 'video' ? videoSource() : audioSource();
      const permission = kind === 'video' ? 'camera' : 'microphone';
      audit.permissions[permission] = 'granted';
      sessionStorage.setItem('fixture-device-grants', JSON.stringify(audit.permissions));
      audit.permissionTargets[permission].dispatchEvent(new Event('change'));
      stream.getTracks().forEach(track => {
        audit.tracks.push(track);
        const source = track.getSettings.bind(track), config = kind === 'video' ? constraints.video : constraints.audio;
        const requested = config && typeof config === 'object' && config.deviceId && typeof config.deviceId === 'object' ? (config.deviceId as ConstrainDOMStringParameters).exact : '';
        track.getSettings = () => ({ ...source(), deviceId: typeof requested === 'string' ? requested || `${kind}-one` : `${kind}-one` });
      });
      if (audit.wait) await new Promise<void>(resolve => { audit.release = resolve; });
      return stream;
    };
    navigator.mediaDevices.enumerateDevices = async () => [
      { deviceId: 'video-one', kind: 'videoinput', label: 'Integrated Camera' }, { deviceId: 'video-two', kind: 'videoinput', label: 'USB Camera' },
      { deviceId: 'audio-one', kind: 'audioinput', label: 'Microphone Array' }, { deviceId: 'audio-two', kind: 'audioinput', label: 'USB Microphone' },
    ].map(value => ({ ...value, groupId: '', toJSON: () => value })) as MediaDeviceInfo[];
    AnalyserNode.prototype.getByteTimeDomainData = values => values.fill(128);
  });
  return state;
}
async function enter(page: Page) {
  await page.goto(attemptPath);
  const dialog = page.getByRole('dialog', { name: 'Cài đặt thiết bị trước khi thi' });
  await expect(dialog.getByRole('button', { name: 'Vào phòng thi' })).toBeDisabled();
  await dialog.getByRole('button', { name: 'Tiếp tục', exact: true }).click();
  await expect(dialog.getByText('Camera đã sẵn sàng', { exact: true })).toBeVisible();
  await expect(dialog.getByText('Microphone đã sẵn sàng', { exact: true })).toBeVisible();
  await expect(dialog.getByRole('meter')).toHaveAttribute('aria-valuenow', '0');
  await dialog.getByRole('button', { name: 'Vào phòng thi' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'Thiết bị giám sát', exact: true })).toBeVisible();
}
async function submit(page: Page) {
  await page.getByRole('button', { name: 'Nộp bài', exact: true }).click();
  await page.getByRole('button', { name: 'Xác nhận nộp bài', exact: true }).click();
}
async function stopped(page: Page) {
  await expect.poll(() => page.evaluate(() => window.examMediaAudit.tracks.every(track => track.readyState === 'ended'))).toBe(true);
}

test('class monitoring sends only cloned video and stopping it preserves student AI media', async ({ page }) => {
  test.setTimeout(90_000);
  await setup(page);
  await page.route('**/api/v1/config/webrtc', route => respond(route, { data: { ice_servers: [] } }));
  let signaling: WebSocketRoute | undefined;
  const answers: unknown[] = [];
  await page.routeWebSocket('**/api/v1/ws/call/**', socket => {
    signaling = socket;
    socket.onMessage(raw => { const message = JSON.parse(String(raw)); if (message.type === 'answer') answers.push(message); });
  });
  await page.addInitScript(() => {
    window.monitorTrackAudit = [];
    const addTrack = RTCPeerConnection.prototype.addTrack;
    RTCPeerConnection.prototype.addTrack = function (track, ...streams) {
      window.monitorTrackAudit.push(track);
      return addTrack.call(this, track, ...streams);
    };
  });
  await enter(page);
  await expect.poll(() => Boolean(signaling)).toBe(true);
  const offer = await page.evaluate(async () => {
    const peer = new RTCPeerConnection({ iceServers: [] });
    peer.addTransceiver('video', { direction: 'recvonly' });
    const description = await peer.createOffer();
    peer.close();
    return description;
  });
  signaling!.send(JSON.stringify({ type: 'offer', payload: offer, purpose: 'monitor' }));
  await expect.poll(() => answers.length).toBe(1);
  expect(await page.evaluate(() => window.monitorTrackAudit.map(track => track.kind))).toEqual(['video']);
  expect(await page.evaluate(() => window.monitorTrackAudit.every(track => track.readyState === 'live' && !window.examMediaAudit.tracks.includes(track)))).toBe(true);
  await expect(page.locator('.student-call-banner')).toHaveCount(0);
  signaling!.send(JSON.stringify({ type: 'call-end' }));
  await expect.poll(() => page.evaluate(() => window.monitorTrackAudit.every(track => track.readyState === 'ended'))).toBe(true);
  expect(await page.evaluate(() => window.examMediaAudit.tracks.filter(track => track.readyState === 'live').map(track => track.kind).sort())).toEqual(['audio', 'video']);
});

test('AI lock acknowledgement stops camera and teacher reopening returns student to saved attempt', async ({ page }) => {
  const state = await setup(page);
  let lock = false;
  await page.route('**/api/v1/proctoring/sessions/attempt-ux/input-capabilities', route => respond(route, { data: { enabled: true, frame_interval_ms: 200 } }));
  await page.route('**/api/v1/proctoring/sessions/attempt-ux/frame', route => {
    if (lock && route.request().method() !== 'OPTIONS') state.status = 'terminated';
    return respond(route, { data: { processed: true, ...(lock ? { attempt_status: 'terminated' } : {}) } });
  });
  await page.route('**/api/v1/attempts/attempt-ux/result', route => respond(route, { data: {
    id: attemptId, exam_id: examId, exam_title: 'Bài thi kiểm tra trải nghiệm', status: 'terminated',
    score: null, max_score: 2, questions: [], show_answers: false,
    attempt_lock: { locked_by_policy: true, threshold: 3, warning_count: 3 },
  } }));
  await enter(page);
  lock = true;
  await expect(page).toHaveURL(new RegExp(`${resultPath}$`));
  await expect(page.getByRole('heading', { name: 'Bài thi đang tạm khóa để giám thị kiểm tra' })).toBeVisible();
  await expect(page.getByText('Điểm tổng', { exact: true })).toHaveCount(0);
  await stopped(page);
  state.status = 'in_progress'; lock = false;
  await expect(page).toHaveURL(new RegExp(`${attemptPath}$`), { timeout: 10_000 });
  await expect(page.getByRole('dialog', { name: 'Cài đặt thiết bị trước khi thi' })).toBeVisible();
});

// Synthetic live MediaStreamTracks and mocked HTTP responses test the production exam hook.
// These regressions do not establish physical-webcam/model accuracy.
test('camera preview draws separate object boxes and head direction and expires stale results', async ({ page }, testInfo) => {
  await setup(page);
  let active = true, head = 'HEAD_LEFT', face = { status: 'detected', bbox: [.37, .16, .61, .5] as number[] | null };
  await page.route('**/api/v1/proctoring/sessions/attempt-ux/input-capabilities', route => respond(route, {
    data: { enabled: true, frame_interval_ms: 200, gaze_calibration_enabled: false },
  }));
  await page.route('**/api/v1/proctoring/sessions/attempt-ux/frame', route => {
    const requested = route.request().postDataBuffer()?.includes(Buffer.from('name="preview"'));
    return respond(route, { data: { processed: true, preview: requested && active ? {
      head, face, eyes: 'GAZE_CENTER',
      raw_boxes: [{ class_id: 0, bbox: [.31,.08,.68,.66] }, { class_id: 2, bbox: [.84,.05,1,.49] }],
      boxes: [
        { class_id: 0, bbox: [.31, .08, .68, .66] }, { class_id: 1, bbox: [.13, .53, .94, .99] },
        { class_id: 4, bbox: [.59, .43, .65, .52] }, { class_id: 8, bbox: [.2, .4, .6, .8] },
      ],
    } : {} } });
  });
  await enter(page);
  const camera = page.getByRole('region', { name: 'Thiết bị giám sát' });
  await expect(camera.locator('svg.camera-boxes text')).toHaveText(['Người', 'Sách', 'Tai nghe']);
  await expect(camera).toContainText('Đầu quay trái · Mắt ở giữa');
  await expect(camera).not.toContainText('Điện thoại');
  const faceRect = camera.locator('.face-frame');
  await expect(faceRect).toHaveAttribute('data-tone', 'away');
  await camera.screenshot({ path: testInfo.outputPath('camera-preview.png') });
  head = 'HEAD_NEUTRAL';
  await expect(faceRect).toHaveAttribute('data-tone', 'center');
  await expect(camera).toContainText('Đầu thẳng · Mắt ở giữa');
  await camera.getByRole('button', { name: 'Thu nhỏ camera giám sát' }).click();
  face = { status: 'missing', bbox: null };
  await expect(camera.getByText('Không thấy mặt.', { exact: false })).toBeVisible();
  await camera.getByRole('button', { name: 'Mở rộng camera giám sát' }).click();
  await expect(camera).toContainText('Không thấy mặt');
  await expect(faceRect).toHaveCount(0);
  face = { status: 'detected', bbox: [.37, .16, .61, .5] };
  await expect(faceRect).toBeVisible();
  const inspect = camera.getByRole('checkbox', { name: 'Xem khung YOLO gốc' });
  await inspect.check();
  await expect(camera.locator('svg.camera-boxes text')).toHaveText(['Người', 'Điện thoại']);
  await inspect.uncheck();
  await expect(camera).not.toContainText('Điện thoại');
  active = false;
  await expect(camera.locator('svg.camera-boxes rect')).toHaveCount(0);
  await expect(camera.getByLabel('Hướng hiện tại')).toHaveCount(0);
  await expect(camera).not.toContainText('Đầu quay trái');
});

test('neutral gaze calibration status is visible in production and recovers without blocking the exam', async ({ page }, testInfo) => {
  await setup(page);
  let status = 'COLLECTING';
  const progress = () => ({ status, valid_frames: status === 'READY' ? 15 : 0, required_frames: 15 });
  await page.route('**/api/v1/proctoring/sessions/attempt-ux/input-capabilities', route => respond(route, {
    data: { enabled: true, frame_interval_ms: 200, gaze_calibration_enabled: false, gaze_calibration: progress() },
  }));
  await page.route('**/api/v1/proctoring/sessions/attempt-ux/frame', route => respond(route, {
    data: { processed: true, gaze_calibration: progress() },
  }));
  await enter(page);
  const banner = page.getByRole('status', { name: 'Hiệu chuẩn hướng nhìn' });
  await expect(banner).toContainText('Đang hiệu chuẩn hướng nhìn');
  await expect(page.getByRole('region', { name: 'Developer gaze calibration' })).toHaveCount(0);
  status = 'NEEDS_NEUTRAL';
  await expect(banner).toContainText('Không thể hiệu chuẩn');
  await expect(page.getByRole('button', { name: 'Nộp bài', exact: true })).toBeEnabled();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(banner).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('calibration-mobile.png'), fullPage: true });
  status = 'READY';
  await expect(banner).toHaveCount(0);
  status = 'UNAVAILABLE';
  await expect(banner).toContainText('tạm thời gián đoạn');
  status = 'READY';
  await expect(banner).toHaveCount(0);
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.reload();
  await expect(banner).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath('calibration-desktop.png'), fullPage: true });
});

test('shared warning count includes browser alerts and reconciles with the lock count', async ({page}) => {
  const state = await setup(page, false);
  let count = 2;
  await page.route('**/proctoring/sessions/attempt-ux/warnings', route =>
    respond(route,{data:[],meta:{warning_count:count}}));
  await page.goto(attemptPath);
  const counter = page.locator('.attempt-timer span').filter({hasText:'Số lần vi phạm'});
  await expect(counter.locator('strong')).toHaveText('2');
  count = 3;
  await page.evaluate(() => document.dispatchEvent(new Event('copy')));
  await expect(counter.locator('strong')).toHaveText('3');
  await expect(page.getByRole('dialog')).toContainText('Tổng số cảnh báo: 3');
  await expect.poll(() => state.violations.length).toBe(1);
  count = 2;
  await expect(counter.locator('strong')).toHaveText('2');
});

test('repeated AI incident reopens warning with count, but acknowledgements survive reload', async ({ page }) => {
  test.setTimeout(90000);
  await setup(page, false);
  let count = 1;
  const warning = { id: 'same-database-event', event_type: 'object_phone',
    occurred_at: new Date().toISOString() };
  await page.route('**/api/v1/proctoring/sessions/attempt-ux/warnings', route =>
    respond(route, { data: [{ ...warning, occurrence_count: count }] }));
  await page.goto(attemptPath);
  const dialog = page.getByRole('dialog', { name: 'Cảnh báo giám sát' });
  await expect(dialog).toContainText('Phát hiện điện thoại');
  await expect(dialog).toContainText('Tổng số cảnh báo: 1');
  await dialog.getByRole('button', { name: 'Đã hiểu, tiếp tục làm bài' }).click();
  await expect(dialog).toHaveCount(0);
  // Continuous frames are deduplicated by the server: the same count is silent.
  await page.waitForTimeout(2200);
  await expect(dialog).toHaveCount(0);

  // Phone removed, then brought back -> backend increments this record's count.
  count = 2;
  await expect(dialog).toContainText('Phát hiện điện thoại');
  await expect(dialog).toContainText('Tổng số cảnh báo: 2');
  await dialog.getByRole('button', { name: 'Đã hiểu, tiếp tục làm bài' }).click();
  await expect(dialog).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Câu hỏi 1' })).toBeVisible();
  await expect(dialog).toHaveCount(0);

  count = 3;
  await expect(dialog).toContainText('Tổng số cảnh báo: 3');
  await dialog.getByRole('button', { name: 'Đã hiểu, tiếp tục làm bài' }).click();
  await expect(dialog).toHaveCount(0);
});

test('phone detection and exact gaze/head directions coexist in the Student warning dialog', async ({ page }) => {
  test.setTimeout(90000);
  await setup(page, false);
  const now = new Date().toISOString();
  const phone = { id: 'synthetic-phone-alert', event_type: 'object_phone', occurred_at: now, occurrence_count: 1 };
  let direction = { id: 'synthetic-gaze-left', event_type: 'gaze_away', occurred_at: now,
    occurrence_count: 1, direction_label: 'Liếc mắt sang trái' };
  await page.route('**/api/v1/proctoring/sessions/attempt-ux/warnings', route =>
    respond(route, { data: [phone, direction] }));
  await page.goto(attemptPath);
  const dialog = page.getByRole('dialog', { name: 'Cảnh báo giám sát' });
  // A gaze warning must never hide a simultaneously detected phone.
  await expect(dialog).toContainText('Phát hiện điện thoại');
  await expect(dialog).toContainText('Liếc mắt sang trái');
  await expect(dialog).toContainText('Tổng số cảnh báo: 2');
  await expect(dialog).toContainText('Vui lòng cất điện thoại khỏi khu vực làm bài.');
  await dialog.getByRole('button', { name: 'Đã hiểu, tiếp tục làm bài' }).click();
  await expect(dialog).toHaveCount(0);
  await page.evaluate(() => document.dispatchEvent(new Event('copy')));
  await expect(dialog).toContainText('Tổng số cảnh báo: 3');
  await dialog.getByRole('button', { name: 'Đã hiểu, tiếp tục làm bài' }).click();
  for (const [id, event_type, direction_label] of [
    ['gaze-right', 'gaze_away', 'Liếc mắt sang phải'],
    ['gaze-up', 'gaze_away', 'Nhìn lên trên'],
    ['gaze-down', 'gaze_away', 'Nhìn xuống dưới'],
    ['head-right', 'head_turned', 'Quay đầu sang phải'],
    ['repeated-gaze', 'gaze_repeated', 'Nhìn lệch lặp lại cùng hướng: 4.2 giây, 3 lượt trong 30 giây. Hướng nổi bật: liếc mắt sang trái.'],
  ]) {
    direction = { ...direction, id: `synthetic-${id}`, event_type, direction_label };
    await expect(dialog).toContainText(direction_label);
    await dialog.getByRole('button', { name: 'Đã hiểu, tiếp tục làm bài' }).click();
    await expect(dialog).toHaveCount(0);
  }
});

test('different recorded gaze directions remain visible and acknowledged history stays silent', async ({ page }) => {
  await setup(page, false);
  const now = new Date().toISOString();
  let records = [
    { id: 'new-right', event_type: 'gaze_away', occurred_at: now, occurrence_count: 1, direction_label: 'Liếc mắt sang phải' },
    { id: 'older-left', event_type: 'gaze_away', occurred_at: now, occurrence_count: 1, direction_label: 'Liếc mắt sang trái' },
    { id: 'book', event_type: 'object_book', occurred_at: now, occurrence_count: 1, direction_label: '' },
    { id: 'head-up', event_type: 'head_turned', occurred_at: now, occurrence_count: 1, direction_label: 'Ngẩng đầu lên' },
  ];
  await page.route('**/api/v1/proctoring/sessions/attempt-ux/warnings', route => respond(route, { data: records }));
  await page.goto(attemptPath);
  const dialog = page.getByRole('dialog', { name: 'Cảnh báo giám sát' });
  for (const text of ['Liếc mắt sang phải', 'Liếc mắt sang trái', 'Phát hiện sách', 'Ngẩng đầu lên']) {
    await expect(dialog.getByText(text, { exact: true })).toBeVisible();
  }
  await dialog.getByRole('button', { name: 'Đã hiểu, tiếp tục làm bài' }).click();
  await expect(dialog).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Câu hỏi 1' })).toBeVisible();
  await expect(dialog).toHaveCount(0);
  records = [{ ...records[0], id: 'new-down', direction_label: 'Nhìn xuống dưới' }, ...records];
  await expect(dialog).toContainText('Nhìn xuống dưới');
  await expect(dialog).not.toContainText('Ngẩng đầu lên');
  await expect(dialog).not.toContainText('Liếc mắt sang trái');
});

test('SEB resume redirects to the configuration for the matching exam', async ({page}) => {
  await setup(page, false);
  await page.route('**/api/v1/attempts/attempt-ux', route => respond(route, {error: {
    code: 'SEB_REQUIRED', message: 'SEB', details: {exam_id: 'exam-ux'},
  }}, 403));
  await page.goto(attemptPath);
  await expect(page).toHaveURL(/student\/exams\/exam-ux\/verify$/);
});

test('SEB gate precedes camera and timer and allows verified entry', async ({page}) => {
  const state = await setup(page, false);
  let verified = false;
  await page.route('**/api/v1/exams/exam-ux', route => respond(route, {data: {
    id: 'exam-ux', title: 'Đề SEB', require_seb: true, seb_verified: verified,
    seb_config: 'YWJj', require_camera: false, require_mic: false, duration_minutes: 30,
  }}));
  await page.goto('/student/exams/exam-ux/verify');
  const download = page.getByRole('link', {name: /Tải cấu hình/});
  await expect(download).toHaveAttribute('download', 'ProctoOwl-exam-ux.seb');
  await expect(download).toHaveCSS('color', 'rgb(255, 255, 255)');
  expect(state.starts).toHaveLength(0);
  expect(state.entryChecks).toBe(0);
  verified = true;
  await page.reload();
  await expect(page.locator('.verify-grid')).toBeVisible();
  await expect(download).toHaveCount(0);
  expect(state.starts).toHaveLength(0);
});

test('exam restrictions block clipboard actions and hide questions until focus returns', async ({ page }) => {
  const state = await setup(page, false);
  await page.goto(attemptPath);
  const question = page.getByRole('heading', { name: 'Câu hỏi 1' });
  await expect(question).toBeVisible();
  for (const action of ['copy','cut','paste','dragstart','drop','contextmenu','F12']) {
    const blocked = await page.evaluate(name => {
      const event = name === 'F12' ? new KeyboardEvent('keydown', {key:name, cancelable:true})
        : new Event(name, {cancelable:true});
      return !document.dispatchEvent(event);
    }, action);
    expect(blocked).toBe(true);
  }
  await expect.poll(() => state.violations).toContain('devtools_open');
  await page.evaluate(() => window.dispatchEvent(new Event('blur')));
  await expect(question).toBeHidden();
  await expect.poll(() => state.violations).toContain('window_blur');
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(question).toBeVisible();
});
test('Student warnings: browser violations appear immediately and report delivery failures honestly', async ({ page }) => {
  test.setTimeout(90000);
  const state = await setup(page, false);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/attempts/attempt-ux/violations', async route => {
    if (route.request().method() === 'OPTIONS') return respond(route, {});
    await pending;
    return respond(route, { data: { locked: false, attempt_status: 'in_progress' } });
  });
  await page.goto(attemptPath);
  await expect(page.getByRole('heading', { name: 'Câu hỏi 1' })).toBeVisible();
  await page.evaluate(() => document.dispatchEvent(new Event('copy')));
  const warning = page.getByRole('dialog', { name: 'Cảnh báo giám sát' });
  await expect(warning).toContainText('Sao chép');
  await expect(warning).toContainText('Đang gửi cảnh báo');
  release();
  await expect(warning).toContainText('Đã ghi nhận để giáo viên xem xét.');
  await warning.getByRole('button', { name: 'Đã hiểu, tiếp tục làm bài' }).click();
  await page.route('**/attempts/attempt-ux/violations', route => respond(route, { error: { message: 'offline' } }, 503));
  await page.evaluate(() => document.dispatchEvent(new Event('paste')));
  await expect(warning).toContainText('Dán nội dung');
  await expect(warning).toContainText('Chưa gửi được cảnh báo tới máy chủ');
  await warning.getByRole('button', { name: 'Đã hiểu, tiếp tục làm bài' }).click();
  await page.getByRole('radio').first().check();
  await expect.poll(() => state.answers.length).toBe(1);
  await page.getByRole('button', { name: 'Câu tiếp theo' }).click();
  await expect(page.getByRole('heading', { name: 'Câu hỏi 2' })).toBeVisible();
  await page.screenshot({ path: 'artifacts/student-warnings/browser-delivery.png', fullPage: true });
});

test('Student warnings: AI alerts persist, dismiss without reopening, recover and fit mobile dark mode', async ({ page }) => {
  test.setTimeout(90000);
  await setup(page, false);
  const warning = { id: 'phone-event', event_type: 'object_phone', occurred_at: new Date().toISOString(), occurrence_count: 1 };
  let items = [warning, { ...warning, id: 'face-event', event_type: 'face_not_detected' }], failed = false, reads = 0;
  await page.route('**/proctoring/sessions/attempt-ux/warnings', route => {
    if (route.request().method() !== 'OPTIONS') reads++;
    return respond(route, failed ? { error: { message: 'unavailable' } } : { data: items }, failed ? 503 : 200);
  });
  let report: Record<string,string> | undefined;
  await page.route('**/api/v1/learning/reviews', route => {
    if (route.request().method() === 'POST') report = route.request().postDataJSON();
    return respond(route, { data: { id: 'submitted-report' } });
  });
  await page.goto(attemptPath, { waitUntil: 'domcontentloaded' });
  const alerts = page.getByRole('dialog', { name: 'Cảnh báo giám sát' });
  await expect(alerts).toContainText('Phát hiện điện thoại');
  await expect(alerts).toContainText('Không phát hiện khuôn mặt');
  await expect(alerts).toContainText('Vui lòng cất điện thoại');
  await alerts.getByRole('button', { name: 'Báo giám sát sai' }).first().click();
  await alerts.getByLabel('Nội dung giải trình').fill('Camera nhận nhầm màn hình phía sau.');
  await alerts.getByRole('button', { name: 'Gửi yêu cầu' }).click();
  await expect(alerts.getByRole('status')).toContainText('Đã gửi yêu cầu cho giảng viên');
  expect(report).toMatchObject({ kind: 'PROCTOR', attempt_id: 'attempt-ux', event_id: warning.id });
  await page.screenshot({ path: 'artifacts/student-warnings/desktop.png', fullPage: true });
  await alerts.getByRole('button', { name: 'Đã hiểu, tiếp tục làm bài' }).click();
  const previous = reads;
  await expect.poll(() => reads).toBeGreaterThan(previous);
  await expect(alerts).toHaveCount(0);
  items = [{ ...warning, occurrence_count: 2 }];
  await expect(alerts).toContainText('Phát hiện điện thoại');
  await expect(alerts).not.toContainText('Không phát hiện khuôn mặt');
  failed = true;
  await expect(page.getByRole('status').filter({ hasText: 'Chưa cập nhật được cảnh báo' })).toBeVisible();
  failed = false;
  await expect(page.getByText('Chưa cập nhật được cảnh báo giám sát.', { exact: false })).toHaveCount(0);
  await page.reload();
  await expect(alerts).toContainText('Phát hiện điện thoại');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => document.documentElement.dataset.theme = 'dark');
  await expect(alerts).toBeVisible();
  const box = (await alerts.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(391);
  await page.screenshot({ path: 'artifacts/student-warnings/mobile-dark.png', fullPage: true });
});

test('AI sampling: recovers from capability errors and delayed camera session startup', async ({ page }) => {
  test.setTimeout(90000);
  await setup(page);
  let capabilities = 0, frames = 0;
  const warnings: string[] = [];
  page.on('console', message => { if (message.type() === 'warning' && message.text().includes('[proctor-input]')) warnings.push(message.text()); });
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities', route => {
    if (route.request().method() === 'OPTIONS') return respond(route, {});
    capabilities++;
    return capabilities === 1 ? respond(route, {}, 500) : respond(route, { data: { enabled: true, frame_interval_ms: 100 } });
  });
  await page.route('**/proctoring/sessions/attempt-ux/frame', route => {
    if (route.request().method() === 'OPTIONS') return respond(route, {});
    frames++;
    expect(route.request().headers()['content-type']).toContain('multipart/form-data');
    expect(route.request().postDataBuffer()?.includes(Buffer.from('image/jpeg'))).toBe(true);
    return frames === 1 ? respond(route, { error: { code: 'CAMERA_SESSION_REQUIRED' } }, 409) : respond(route, { data: { processed: true } });
  });
  await enter(page);
  await expect.poll(() => frames, { timeout: 20000 }).toBeGreaterThanOrEqual(3);
  expect(capabilities).toBe(2);
  expect(warnings.some(message => message.includes('capabilities_unavailable'))).toBe(true);
  expect(warnings.some(message => message.includes('camera_session_pending'))).toBe(true);
  expect(warnings.join(' ')).not.toMatch(/synthetic-token|attempt-ux|Bearer/);
});

test('AI sampling: slow single-flight frames leave navigation and answer saving responsive', async ({ page }) => {
  test.setTimeout(90000);
  const state = await setup(page);
  let frames = 0, concurrent = 0, maximum = 0, capabilities = 0;
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities', route => {
    if (route.request().method() !== 'OPTIONS') capabilities++;
    return respond(route, { data: { enabled: true, frame_interval_ms: 100 } });
  });
  await page.route('**/proctoring/sessions/attempt-ux/frame', async route => {
    if (route.request().method() === 'OPTIONS') return respond(route, {});
    frames++; concurrent++; maximum = Math.max(maximum, concurrent);
    if (frames === 1) await pending;
    concurrent--; return respond(route, { data: { processed: true } });
  });
  await enter(page);
  await expect.poll(() => frames).toBe(1);
  try {
    await page.locator('.answer-option').first().click();
    await expect.poll(() => state.answers.length).toBe(1);
    await page.locator('.question-index-list button').nth(1).click();
    await expect(page.locator('.question-main h2')).toHaveText('Câu hỏi 2');
    await page.getByRole('button', { name: 'Thu nhỏ camera giám sát' }).click();
    expect(frames).toBe(1);
    expect(capabilities).toBe(1);
  } finally { release(); }
  await expect.poll(() => frames).toBeGreaterThanOrEqual(3);
  expect(maximum).toBe(1);
  expect(capabilities).toBe(1);
});

test('AI sampling: unavailable worker backs off and recovers; inactive attempt stops capture', async ({ page }) => {
  test.setTimeout(90000);
  await setup(page);
  let frames = 0, stopped = false;
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities', route => respond(route, { data: { enabled: true, frame_interval_ms: 100 } }));
  await page.route('**/proctoring/sessions/attempt-ux/frame', route => {
    if (route.request().method() === 'OPTIONS') return respond(route, {});
    frames++;
    if (frames <= 2) return respond(route, { data: { processed: false } });
    if (frames === 4) { stopped = true; return respond(route, { error: { code: 'ATTEMPT_INACTIVE' } }, 409); }
    return respond(route, { data: { processed: true } });
  });
  await enter(page);
  await expect.poll(() => stopped, { timeout: 20000 }).toBe(true);
  await page.waitForTimeout(600);
  expect(frames).toBe(4);
});

test('AI sampling: disabled profiles send no frames and explain the paused state', async ({ page }) => {
  test.setTimeout(90000);
  await setup(page);
  let frames = 0, checked = false;
  const warnings: string[] = [];
  page.on('console', message => { if (message.text().includes('[proctor-input]')) warnings.push(message.text()); });
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities', route => {
    checked = true; return respond(route, { data: { enabled: false, frame_interval_ms: null } });
  });
  await page.route('**/proctoring/sessions/attempt-ux/frame', route => { frames++; return respond(route, { data: { processed: true } }); });
  await enter(page);
  await expect.poll(() => checked).toBe(true);
  await page.waitForTimeout(600);
  expect(frames).toBe(0);
  expect(warnings.some(message => message.includes('models_disabled_or_unconfigured'))).toBe(true);
});

test('silent microphone permits entry and selecting IDs never stops the current stream', async ({ page }) => {
  await setup(page); await enter(page);
  const streamTracks=await page.locator('.proctor-stream-hidden').evaluate(video=>(video as HTMLVideoElement).srcObject instanceof MediaStream?((video as HTMLVideoElement).srcObject as MediaStream).getTracks().map(track=>track.id):[]);
  await expect.poll(() => page.evaluate(() => window.examMediaAudit.tracks.filter(track => track.readyState === 'live').length)).toBe(2);
  await page.getByRole('button', { name: 'Cài đặt thiết bị', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Cài đặt thiết bị', exact: true });
  await expect(dialog.getByRole('button', { name: 'Áp dụng' })).toBeEnabled();
  await expect(dialog.getByRole('meter')).toHaveAttribute('aria-valuenow', '0');
  await dialog.getByRole('button', { name: 'Áp dụng' }).click();
  expect(streamTracks).toHaveLength(2);
  await expect.poll(()=>page.locator('.proctor-stream-hidden').evaluate(video=>((video as HTMLVideoElement).srcObject as MediaStream).getTracks().filter(track=>track.readyState==='live').map(track=>track.id))).toEqual(streamTracks);
});

test('device session: refresh restores completed setup without another pre-exam modal', async ({ page }) => {
  test.setTimeout(90000);
  const state = await setup(page); await enter(page);
  await page.locator('.answer-option').first().click();
  await expect.poll(() => state.answers.length).toBe(1);
  await page.waitForTimeout(1100);
  const before = await page.locator('.attempt-timer strong').last().textContent();
  const requests = await page.evaluate(() => window.examMediaAudit.requests.length);
  await page.reload();
  await expect(page.getByRole('region', { name: 'Thiết bị giám sát', exact: true })).toBeVisible({ timeout: 10000 });
  await expect(page.getByRole('dialog', { name: 'Cài đặt thiết bị trước khi thi', exact: true })).toHaveCount(0);
  await expect(page.locator('.answer-option input').first()).toBeChecked();
  expect(await page.evaluate(() => window.examMediaAudit.requests.length)).toBe(requests);
  expect(state.entryChecks).toBe(2);
  expect(state.starts.every(start => start.resume_attempt_id === attemptId)).toBe(true);
  const seconds = (text: string) => text.split(':').reduce((minutes, value) => minutes * 60 + Number(value), 0);
  expect(seconds((await page.locator('.attempt-timer strong').last().textContent())!)).toBeLessThanOrEqual(seconds(before!));
});

test('device session: navigation, answer saving, status fetches and settings never reopen pre-exam setup', async ({ page }) => {
  test.setTimeout(90000);
  const state = await setup(page); await enter(page);
  const tracks = await page.evaluate(() => window.examMediaAudit.tracks.map(track => track.id));
  const before = await page.locator('.attempt-timer strong').last().textContent();
  await page.locator('.answer-option').first().click();
  await expect.poll(() => state.answers.length).toBe(1);
  await page.getByRole('button', { name: 'Câu tiếp theo', exact: true }).click();
  await page.getByRole('button', { name: 'Câu trước', exact: true }).click();
  await expect(page.locator('.answer-option input').first()).toBeChecked();
  await page.evaluate(() => { window.dispatchEvent(new Event('focus')); window.dispatchEvent(new Event('pageshow')); });
  await expect.poll(() => state.calls.filter(call => call.method === 'GET').length).toBeGreaterThanOrEqual(2);
  await page.getByRole('button', { name: 'Cài đặt thiết bị', exact: true }).click();
  const settings = page.getByRole('dialog', { name: 'Cài đặt thiết bị', exact: true });
  await expect(settings.getByText('Microphone đã sẵn sàng', { exact: true })).toBeVisible();
  await settings.getByRole('button', { name: 'Đóng', exact: true }).last().click();
  await expect(settings).toHaveCount(0);
  await expect(page.getByRole('dialog', { name: 'Cài đặt thiết bị trước khi thi', exact: true })).toHaveCount(0);
  expect(await page.evaluate(() => window.examMediaAudit.tracks.map(track => track.id))).toEqual(tracks);
  expect(await page.evaluate(() => window.examMediaAudit.tracks.every(track => track.readyState === 'live'))).toBe(true);
  expect(await page.evaluate(() => window.examMediaAudit.requests.length)).toBe(2);
  expect(state.entryChecks).toBe(1);
  expect(await page.locator('.attempt-timer strong').last().textContent()).not.toBe('00:00');
  expect(before).not.toBe('00:00');
});

for (const kind of ['camera', 'microphone'] as const) test(`device session: revoked ${kind} is truthful without reopening setup; manual recovery restores AI frames`, async ({ page }) => {
  test.setTimeout(90000);
  await setup(page);
  let frames = 0;
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities', route => respond(route, { data: { enabled: true, frame_interval_ms: 100 } }));
  await page.route('**/proctoring/sessions/attempt-ux/frame', route => {
    if (route.request().method() !== 'OPTIONS') frames++;
    return respond(route, { data: { processed: true } });
  });
  await enter(page);
  await expect.poll(() => frames).toBeGreaterThanOrEqual(2);
  await page.evaluate(value => {
    const audit = window.examMediaAudit;
    audit.denied = value === 'camera' ? 'video' : 'audio';
    audit.permissions[value] = 'denied';
    audit.permissionTargets[value].dispatchEvent(new Event('change'));
    const track = audit.tracks.find(item => item.kind === (value === 'camera' ? 'video' : 'audio'))!;
    track.stop(); track.dispatchEvent(new Event('ended'));
  }, kind);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.locator('.device-loss-banner')).toBeVisible();
  await page.getByRole('button', { name: 'Cài đặt thiết bị', exact: true }).click();
  const settings = page.getByRole('dialog', { name: 'Cài đặt thiết bị', exact: true });
  await expect(settings.getByRole('button', { name: 'Áp dụng', exact: true })).toBeDisabled();
  await expect(settings.getByText(kind === 'camera'
    ? 'Chưa thể truy cập camera. Vui lòng cấp quyền camera trong trình duyệt.'
    : 'Chưa thể truy cập microphone. Vui lòng cấp quyền microphone trong trình duyệt.', { exact: true })).toBeVisible();
  const pausedFrames = frames;
  await page.waitForTimeout(400); expect(frames).toBeLessThanOrEqual(pausedFrames + 1);
  await page.evaluate(value => {
    const audit = window.examMediaAudit; audit.denied = ''; audit.permissions[value] = 'granted';
    audit.permissionTargets[value].dispatchEvent(new Event('change'));
  }, kind);
  // Permission alone cannot turn an ended stream into a ready device.
  await expect(settings.getByRole('button', { name: 'Áp dụng', exact: true })).toBeDisabled();
  await settings.getByRole('button', { name: 'Thử lại', exact: true }).click();
  await expect(settings.getByRole('button', { name: 'Áp dụng', exact: true })).toBeEnabled();
  await expect(settings.getByText('Microphone đã sẵn sàng', { exact: true })).toBeVisible();
  await settings.getByRole('button', { name: 'Áp dụng', exact: true }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect.poll(() => frames).toBeGreaterThan(pausedFrames + 1);
});

test('device session: reload with revoked permission requires a real check and cannot use completion history alone', async ({ page }) => {
  test.setTimeout(90000);
  const state = await setup(page); await enter(page);
  await page.evaluate(() => { sessionStorage.setItem('fixture-device-denied', 'audio'); });
  await page.reload();
  const gate = page.getByRole('dialog', { name: 'Cài đặt thiết bị trước khi thi', exact: true });
  await expect(gate).toBeVisible();
  expect(await page.evaluate(() => window.examMediaAudit.requests.length)).toBe(0);
  await gate.getByRole('button', { name: /^(Tiếp tục|Thử lại)$/ }).click();
  await expect(gate.getByRole('button', { name: 'Vào phòng thi', exact: true })).toBeDisabled();
  expect(state.starts).toHaveLength(1);
  await page.evaluate(() => { sessionStorage.removeItem('fixture-device-denied'); window.examMediaAudit.denied = ''; });
  await gate.getByRole('button', { name: 'Thử lại', exact: true }).click();
  await expect(gate.getByRole('button', { name: 'Vào phòng thi', exact: true })).toBeEnabled();
  await gate.getByRole('button', { name: 'Vào phòng thi', exact: true }).click();
  await expect(gate).toHaveCount(0);
});

test('device session: refresh still requires a valid identity proof for the same attempt', async ({ page }) => {
  test.setTimeout(90000);
  const state = await setup(page); await enter(page); state.entryVerified = false;
  await page.reload();
  const gate = page.getByRole('dialog', { name: 'Cài đặt thiết bị trước khi thi', exact: true });
  await expect(gate).toBeVisible();
  await expect(gate.getByRole('alert')).toBeVisible();
  expect(state.starts).toHaveLength(1);
  state.entryVerified = true;
  await gate.getByRole('button', { name: 'Thử xác minh lại', exact: true }).click();
  await expect(gate).toHaveCount(0);
  expect(state.starts).toHaveLength(2);
  expect(state.starts[1].resume_attempt_id).toBe(attemptId);
});

test('device session: completion does not apply to another attempt or changed requirements', async ({ page }) => {
  test.setTimeout(90000);
  const state = await setup(page); state.requireMic = false;
  await page.goto(attemptPath);
  const gate = page.getByRole('dialog', { name: 'Cài đặt thiết bị trước khi thi', exact: true });
  await gate.getByRole('button', { name: 'Tiếp tục', exact: true }).click();
  await expect(gate.getByRole('button', { name: 'Vào phòng thi', exact: true })).toBeEnabled();
  await gate.getByRole('button', { name: 'Vào phòng thi', exact: true }).click();
  await expect(gate).toHaveCount(0);
  state.requireMic = true;
  await page.reload();
  await expect(gate).toBeVisible();
  expect(await page.evaluate(() => window.examMediaAudit.requests.length)).toBe(0);
  await page.evaluate(() => {
    const value = sessionStorage.getItem('proctoowl:exam-device-setup:attempt-ux');
    sessionStorage.removeItem('proctoowl:exam-device-setup:attempt-ux');
    sessionStorage.setItem('proctoowl:exam-device-setup:another-attempt', value!);
  });
  state.requireMic = false;
  await page.reload();
  await expect(gate).toBeVisible();
  expect(await page.evaluate(() => window.examMediaAudit.requests.length)).toBe(0);
});

test('device session: microphone-only exams restore a real audio track without camera or duplicate setup', async ({ page }) => {
  test.setTimeout(90000);
  const state = await setup(page); state.requireCamera = false;
  await page.goto(attemptPath);
  const gate = page.getByRole('dialog', { name: 'Cài đặt thiết bị trước khi thi', exact: true });
  await gate.getByRole('button', { name: 'Tiếp tục', exact: true }).click();
  await expect(gate.getByText('Microphone đã sẵn sàng', { exact: true })).toBeVisible();
  await gate.getByRole('button', { name: 'Vào phòng thi', exact: true }).click();
  await expect(gate).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('region', { name: 'Thiết bị giám sát', exact: true })).toBeVisible();
  await expect(gate).toHaveCount(0);
  expect(await page.evaluate(() => window.examMediaAudit.requests.map(request => !!request.video))).toEqual([false]);
  expect(await page.evaluate(() => window.examMediaAudit.tracks.map(track => ({ kind: track.kind, state: track.readyState })))).toEqual([{ kind: 'audio', state: 'live' }]);
  expect(state.entryChecks).toBe(0);
});

test('device session: fullscreen exit still blocks answers and records the violation without reopening setup', async ({ page }) => {
  test.setTimeout(90000);
  const state = await setup(page, true, true);
  await page.addInitScript(() => {
    let full = false;
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => full ? document.documentElement : null });
    HTMLElement.prototype.requestFullscreen = async () => { full = true; document.dispatchEvent(new Event('fullscreenchange')); };
    document.exitFullscreen = async () => { full = false; document.dispatchEvent(new Event('fullscreenchange')); };
  });
  await enter(page);
  const fullscreen = page.locator('.fullscreen-overlay');
  await expect(page.locator('.answer-option input').first()).toBeDisabled();
  await fullscreen.getByRole('button', { name: 'Vào chế độ toàn màn hình', exact: true }).click();
  await expect(fullscreen).toHaveCount(0);
  await page.locator('.answer-option').first().click(); await expect.poll(() => state.answers.length).toBe(1);
  await page.evaluate(() => document.exitFullscreen());
  await expect(fullscreen).toBeVisible();
  await expect(page.locator('.answer-option input').first()).toBeDisabled();
  await expect.poll(() => state.violations.includes('fullscreen_exit')).toBe(true);
  await expect(page.getByRole('dialog', { name: 'Cài đặt thiết bị trước khi thi', exact: true })).toHaveCount(0);
  await fullscreen.getByRole('button', { name: 'Vào lại chế độ toàn màn hình', exact: true }).click();
  await expect(fullscreen).toHaveCount(0);
  await expect(page.locator('.answer-option input').first()).toBeChecked();
  await expect(page.locator('.answer-option input').first()).toBeEnabled();
  expect(await page.evaluate(() => window.examMediaAudit.requests.length)).toBe(2);
});

test('submit navigates without reload or waiting for a hanging fullscreen exit and cleans listeners', async ({ page }) => {
  const state = await setup(page); await enter(page);
  await page.evaluate(() => {
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => document.documentElement });
    document.exitFullscreen = () => new Promise<void>(() => {});
  });
  await submit(page);
  // Track cleanup must complete even while fullscreen exit never resolves.
  // Next's cold development-route compilation is separate from that guarantee.
  await stopped(page);
  await expect(page).toHaveURL(new RegExp(`${resultPath}$`), { timeout: 45000 });
  await expect(page.getByRole('heading',{name:'Bài thi kiểm tra trải nghiệm',exact:true})).toBeVisible();
  expect(state.submits).toBe(1); await stopped(page);
  const count = state.calls.length;
  await page.evaluate(() => { document.dispatchEvent(new Event('copy')); document.dispatchEvent(new Event('paste')); window.dispatchEvent(new Event('blur')); document.dispatchEvent(new Event('fullscreenchange')); });
  expect(state.calls.length).toBe(count);
  expect(await page.evaluate(() => performance.getEntriesByType('navigation').map(item => (item as PerformanceNavigationTiming).type))).toEqual(['navigate']);
  await page.goBack();
  await expect(page).not.toHaveURL(new RegExp(`${attemptPath}$`));
});

test('pending answer completes before one submit and double clicks cannot duplicate submission', async ({ page }) => {
  const state = await setup(page, false); await page.goto(attemptPath);
  let releaseSave!: () => void, releaseSubmit!: () => void;
  state.saveGate = new Promise(resolve => { releaseSave = resolve; }); state.submitGate = new Promise(resolve => { releaseSubmit = resolve; });
  await page.locator('.answer-option').first().click();
  await expect.poll(() => state.calls.filter(call => call.path.endsWith('/answers')).length).toBe(1);
  await submit(page); await expect(page.getByRole('button', { name: 'Đang nộp...', exact: true })).toBeDisabled();
  expect(state.submits).toBe(0); releaseSave();
  await expect.poll(() => state.submits).toBe(1); releaseSubmit();
  await expect(page).toHaveURL(new RegExp(`${resultPath}$`)); expect(state.answers[0].answer_content).toBe('A'); expect(state.submits).toBe(1);
});

for (const status of ['submitted', 'auto_submitted', 'terminated']) {
  test(`${status} attempts opened directly or reloaded skip media setup and redirect`, async ({ page }) => {
    const state = await setup(page); state.status = status;
    await page.goto(attemptPath); await expect(page).toHaveURL(new RegExp(`${resultPath}$`));
    await page.goto(attemptPath); await expect(page).toHaveURL(new RegExp(`${resultPath}$`));
    expect(await page.evaluate(() => window.examMediaAudit.requests.length)).toBe(0);
    await expect(page.getByRole('dialog', { name: 'Cài đặt thiết bị trước khi thi' })).toHaveCount(0);
  });
}

test('submit failure keeps media and retry available; generic conflicts are not treated as success', async ({ page }) => {
  const state = await setup(page); await enter(page); state.submitStatus = 409; state.submitCode = 'SYNTHETIC_CONFLICT';
  await submit(page); await expect(page.getByRole('button', { name: 'Thử lại', exact: true })).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`${attemptPath}$`));
  expect(await page.evaluate(() => window.examMediaAudit.tracks.filter(track => track.readyState === 'live').length)).toBe(2);
  await expect(page.getByText('Internal error must not reach UI', { exact: false })).toHaveCount(0);
  state.submitStatus = 200; await page.getByRole('button', { name: 'Thử lại', exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`${resultPath}$`)); await stopped(page);
});

test('HTTP success with an in-progress status never invents a submitted attempt',async({page})=>{
  await setup(page,false);
  await page.route('**/api/v1/attempts/attempt-ux/submit',route=>respond(route,{data:{id:attemptId,exam_id:examId,status:'in_progress'}}));
  await page.goto(attemptPath);await submit(page);
  await expect(page.getByRole('button',{name:'Thử lại',exact:true})).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`${attemptPath}$`));
});

test('camera and microphone permissions show separate friendly errors with retry', async ({ page }) => {
  await setup(page); await page.goto(attemptPath);
  await page.evaluate(() => { window.examMediaAudit.denied = 'audio'; });
  const dialog = page.getByRole('dialog', { name: 'Cài đặt thiết bị trước khi thi' });
  await dialog.getByRole('button', { name: /^(Tiếp tục|Thử lại)$/ }).click();
  await expect(dialog.getByText('Camera đã sẵn sàng', { exact: true })).toBeVisible();
  await expect(dialog.getByText('Chưa thể truy cập microphone. Vui lòng cấp quyền microphone trong trình duyệt.', { exact: true })).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Vào phòng thi' })).toBeDisabled();
  await page.evaluate(() => { window.examMediaAudit.denied = 'video'; });
  await dialog.getByRole('button', { name: 'Thử lại', exact: true }).click();
  await expect(dialog.getByText('Chưa thể truy cập camera. Vui lòng cấp quyền camera trong trình duyệt.', { exact: true })).toBeVisible();
  await expect(dialog.getByText('Microphone đã sẵn sàng', { exact: true })).toBeVisible();
  await page.evaluate(() => { window.examMediaAudit.denied = ''; });
  await dialog.getByRole('button', { name: 'Thử lại', exact: true }).click();
  await expect(dialog.getByRole('button', { name: 'Vào phòng thi' })).toBeEnabled();
  await expect(dialog.getByText('Synthetic technical getUserMedia error', { exact: false })).toHaveCount(0);
});

test('device switching stops old tracks and shares one replacement stream with every preview', async ({ page }) => {
  await setup(page); await enter(page);
  await page.getByRole('button', { name: 'Cài đặt thiết bị', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Cài đặt thiết bị', exact: true });
  await dialog.getByRole('combobox', { name: 'Camera', exact: true }).selectOption('video-two');
  await expect(dialog.getByRole('button', { name: 'Áp dụng' })).toBeEnabled();
  await dialog.getByRole('combobox', { name: 'Microphone', exact: true }).selectOption('audio-two');
  await expect(dialog.getByRole('button', { name: 'Áp dụng' })).toBeEnabled();
  const tracks = await page.evaluate(() => window.examMediaAudit.tracks.map(track => ({ state: track.readyState, kind: track.kind, id: track.getSettings().deviceId })));
  expect(tracks).toHaveLength(6); expect(tracks.slice(0, 4).every(track => track.state === 'ended')).toBe(true);
  expect(tracks.slice(4).map(track => track.id)).toEqual(['video-two', 'audio-two']);
  expect(await page.evaluate(() => Array.from(document.querySelectorAll<HTMLVideoElement>('.proctor-stream-hidden, .floating-camera video, .exam-device-preview video')).every(video => video.srcObject === document.querySelector<HTMLVideoElement>('.proctor-stream-hidden')?.srcObject))).toBe(true);
});

test('exit during a pending permission request stops tracks returned after unmount', async ({ page }) => {
  const state = await setup(page); await page.goto(attemptPath); await page.evaluate(() => { window.examMediaAudit.wait = true; });
  await page.getByRole('button', { name: 'Tiếp tục', exact: true }).click();
  await expect.poll(() => page.evaluate(() => window.examMediaAudit.tracks.length)).toBe(1);
  // The exam hides navigation. A server termination can still unmount the
  // attempt while the browser permission prompt is pending.
  state.status = 'terminated';
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(page).toHaveURL(new RegExp(resultPath + '$'), { timeout: 45000 });
  await expect(page.locator('.attempt-page')).toHaveCount(0);
  await page.evaluate(() => { window.examMediaAudit.release?.(); }); await stopped(page);
  expect(await page.evaluate(() => window.examMediaAudit.requests.length)).toBe(1);
});

test('server termination while open redirects and stops media', async ({ page }) => {
  const state = await setup(page); await enter(page); state.status = 'terminated';
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(page).toHaveURL(new RegExp(`${resultPath}$`)); await stopped(page); expect(state.submits).toBe(0);
});

test('timer auto-submits through the same cleanup and navigation path', async ({ page }) => {
  const state = await setup(page, false); state.deadline = new Date(Date.now() + 1500).toISOString();
  await page.goto(attemptPath); await expect(page).toHaveURL(new RegExp(`${resultPath}$`), { timeout: 9000 }); expect(state.submits).toBe(1);
});

test('active attempt uses the full viewport and restores dashboard navigation on results', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const state = await setup(page, false);
  await page.goto(attemptPath);
  const shell = page.locator('.student-app-shell');
  await expect(page.locator('.attempt-page .attempt-header')).toBeVisible();
  await expect(shell).toHaveClass(/exam-focus-shell/);
  await expect(page.locator('#workspace-sidebar')).toHaveCount(0);
  await expect(page.locator('.topbar')).toHaveCount(0);
  await expect(page.locator('.student-footer')).toHaveCount(0);
  await expect(page.locator('.attempt-footer')).toHaveCSS('left', '0px');
  const main = await page.locator('.attempt-layout').boundingBox();
  expect(main).not.toBeNull();
  expect(main!.x).toBeLessThan(100);
  await expect(page.getByRole('button', { name: 'Nộp bài', exact: true })).toBeVisible();

  // A reload may recreate the exam UI, but must not restore the application chrome.
  await page.reload();
  await expect(page.locator('.attempt-page .attempt-header')).toBeVisible();
  await expect(page.locator('#workspace-sidebar')).toHaveCount(0);
  await expect(page.locator('.topbar')).toHaveCount(0);

  await page.locator('.answer-option').first().click();
  await expect.poll(() => state.answers.length).toBe(1);
  await submit(page);
  await expect(page).toHaveURL(new RegExp(`${resultPath}$`));
  await expect(shell).not.toHaveClass(/exam-focus-shell/);
  await expect(page.locator('#workspace-sidebar')).toBeVisible();
  await expect(page.locator('.topbar')).toBeVisible();
});

for (const width of [320, 375, 768, 1024, 1440]) {
  test(`floating widget fits ${width}px and avoids exam controls`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: width <= 375 ? 650 : 900 }); await setup(page); await enter(page);
    const widget = page.getByRole('region', { name: 'Thiết bị giám sát', exact: true });
    await expect.poll(async () => {
      const rect = (await widget.boundingBox())!;
      return rect.x >= 0 && rect.y >= 0 && rect.x + rect.width <= width && rect.y + rect.height <= page.viewportSize()!.height;
    }).toBe(true);
    if (width < 768) await expect(page.getByRole('button', { name: 'Mở rộng camera giám sát' })).toBeVisible();
    const overlap = await widget.evaluate(element => {
      const a = element.getBoundingClientRect();
      return Array.from(document.querySelectorAll('[data-camera-avoid]')).some(item => { const b = item.getBoundingClientRect(); return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top; });
    });
    expect(overlap).toBe(false); expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await page.screenshot({ path: testInfo.outputPath(`exam-${width}.png`) });
  });
}

test('desktop dragging, collapse, question navigation and stored position preserve active tracks', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 }); await setup(page); await enter(page);
  const widget = page.getByRole('region', { name: 'Thiết bị giám sát', exact: true }), handle = widget.locator('.floating-camera-handle');
  const before = (await widget.boundingBox())!, start = (await handle.boundingBox())!;
  // Drag towards the middle so either default screen edge leaves room to move.
  const dx = before.x < 720 ? 180 : -180;
  await page.mouse.move(start.x + 70, start.y + 20); await page.mouse.down();
  await page.mouse.move(start.x + 70 + dx, start.y - 90, { steps: 8 }); await page.mouse.up();
  const moved = (await widget.boundingBox())!; expect(moved.x).not.toBe(before.x);
  await page.getByRole('button', { name: 'Câu tiếp theo', exact: true }).click();
  expect((await widget.boundingBox())!.x).toBe(moved.x);
  await page.getByRole('button', { name: 'Thu nhỏ camera giám sát' }).click();
  await expect(widget.locator('video')).toHaveCount(0);
  expect(await page.evaluate(() => window.examMediaAudit.tracks.filter(track => track.readyState === 'live').length)).toBe(2);
  await page.getByRole('button', { name: 'Mở rộng camera giám sát' }).click();
  await expect(widget.locator('video')).toBeVisible();
  await handle.focus(); await page.keyboard.press('ArrowRight');
  const saved = await page.evaluate(() => JSON.parse(sessionStorage.getItem('ai-procto-camera:attempt-ux')!)); expect(saved.x).toBeGreaterThan(moved.x);
  // The active exam is intentionally distraction-free: navigate via the URL to test cleanup.
  await page.goto('/student'); await stopped(page);
  await page.goto(attemptPath);
  await expect(widget).toBeVisible();
  await expect(page.getByRole('dialog', { name: 'Cài đặt thiết bị trước khi thi', exact: true })).toHaveCount(0);
  await expect.poll(async () => (await widget.boundingBox())!.x).toBe(saved.x);
});

for (const width of [360, 390, 430, 820, 1024]) test(`polish: camera leaves exam controls clear at ${width}px`, async ({ page }, info) => {
  await page.setViewportSize({ width, height: 640 }); await setup(page); await enter(page);
  await expect(page.locator('#workspace-sidebar')).toHaveCount(0);
  await expect(page.locator('.topbar')).toHaveCount(0);
  const widget = page.getByRole('region', { name: 'Thiết bị giám sát', exact: true });
  const clear = async () => {
    await expect(widget).toBeVisible();
    await expect.poll(() => widget.evaluate(node => {
      const a = node.getBoundingClientRect();
      return Array.from(document.querySelectorAll<HTMLElement>('[data-camera-avoid], .question-index-list, .topbar, .sidebar')).filter(element => {
        if (!element.getClientRects().length || getComputedStyle(element).visibility === 'hidden') return false;
        const b = element.getBoundingClientRect(); return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
      }).map(element => element.className);
    })).toEqual([]);
  };
  for (const top of [0, 200, 10000, 0]) {
    await page.evaluate(y => scrollTo(0, y), top); await clear();
  }
  await page.getByRole('button', { name: /^(Mở rộng|Thu nhỏ) camera giám sát$/ }).click();
  await clear();
  await page.screenshot({ path: info.outputPath(`camera-polish-${width}.png`) });
  expect(await page.evaluate(() => window.examMediaAudit.tracks.filter(track => track.readyState === 'live').length)).toBe(2);
});

test('first fullscreen prompt is a requirement, while exit after entry is a violation', async ({ page }) => {
  const state=await setup(page, false, true);
  await page.addInitScript(() => {
    let full = false;
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => full ? document.documentElement : null });
    Object.defineProperty(HTMLElement.prototype, 'requestFullscreen', {
      configurable: true,
      value: async function () { full = true; document.dispatchEvent(new Event('fullscreenchange')); }
    });
    Object.defineProperty(document, 'exitFullscreen', {
      configurable: true,
      value: async () => { full = false; document.dispatchEvent(new Event('fullscreenchange')); }
    });
  });
  await page.goto(attemptPath);
  const prompt=page.getByRole('dialog', { name: 'Bài thi yêu cầu chế độ toàn màn hình' });
  await expect(prompt).toBeVisible();
  await expect(page.locator('#workspace-sidebar')).toHaveCount(0);
  await expect(page.locator('.topbar')).toHaveCount(0);
  await expect(prompt).toContainText('Để bắt đầu làm bài');
  expect(state.calls.filter(call=>call.path.endsWith('/violations'))).toHaveLength(0);
  await prompt.getByRole('button',{name:'Vào chế độ toàn màn hình',exact:true}).click();
  await expect(prompt).toHaveCount(0);
  await expect.poll(()=>page.evaluate(()=>Boolean(document.fullscreenElement))).toBe(true);
  expect(state.calls.filter(call=>call.path.endsWith('/violations'))).toHaveLength(0);
  await page.evaluate(()=>document.exitFullscreen());
  const exitPrompt=page.getByRole('dialog',{name:'Bạn đã thoát chế độ toàn màn hình'});
  await expect(exitPrompt).toBeVisible();
  await expect(exitPrompt.getByRole('button',{name:'Vào lại chế độ toàn màn hình'})).toBeVisible();
  await expect.poll(()=>state.calls.filter(call=>call.path.endsWith('/violations')).length).toBe(1);
  await exitPrompt.getByRole('button',{name:'Vào lại chế độ toàn màn hình'}).click();
  await expect(exitPrompt).toHaveCount(0);
  await expect.poll(()=>page.evaluate(()=>Boolean(document.fullscreenElement))).toBe(true);
  expect(state.calls.filter(call=>call.path.endsWith('/violations'))).toHaveLength(1);
});

test('device entry shows initial fullscreen requirement only after preflight, not an exit warning', async ({ page }) => {
  await setup(page, true, true);
  await page.goto(attemptPath);
  const devices=page.getByRole('dialog',{name:'Cài đặt thiết bị trước khi thi'});
  await expect(devices).toBeVisible();
  await expect(page.locator('.fullscreen-overlay')).toHaveCount(0);
  await devices.getByRole('button',{name:'Tiếp tục',exact:true}).click();
  await devices.getByRole('button',{name:'Vào phòng thi'}).click();
  await expect(devices).toHaveCount(0);
  const prompt=page.getByRole('dialog',{name:'Bài thi yêu cầu chế độ toàn màn hình'});
  await expect(prompt).toBeVisible();
  await expect(page.getByRole('dialog',{name:'Bạn đã thoát chế độ toàn màn hình'})).toHaveCount(0);
});


// Keep the blue fixture: this checkpoint proposes a phone on a blue field.
// That must only trigger verification, never a client-issued violation.
for (const scenario of ['quiet','blue-obstruction','missing-face','fallback'] as const) {
  test('client screening: '+scenario, async ({page})=>{
    test.setTimeout(65000);
    const state=await setup(page);
    let fullRecordings = 0;
    page.on('request', r => {
      if (r.method()==='POST' && r.url().endsWith('/recording')) fullRecordings++;
    });
    if (scenario==='quiet' || scenario==='missing-face') {
      await page.addInitScript(()=>sessionStorage.setItem('qa-plain','1'));
    }
    let uploads=0;
    const gaze=scenario==='missing-face';
    if (scenario==='fallback') await page.route('**/proctor-v1/worker.js*', route=>route.abort());
    await page.route('**/proctoring/sessions/attempt-ux/input-capabilities', route=>respond(route,{data:{
      enabled:true,frame_interval_ms:250,diagnostics_enabled:true,
      client_screening:{version:1,objects:true,gaze},
      ...(gaze?{gaze_calibration:{status:'READY',valid_frames:15,required_frames:15}}:{}),
    }}));
    await page.route('**/proctoring/sessions/attempt-ux/frame',route=>{
      if (route.request().method()==='POST') {
        expect(route.request().postDataBuffer()?.includes(Buffer.from('image/jpeg'))).toBeTruthy();
        uploads++;
      }
      return respond(route,{data:{processed:true}});
    });
    await enter(page);
    if (scenario==='fallback') {
      await expect(page.getByText('Máy chủ đang phân tích ảnh camera định kỳ.')).toBeVisible({timeout:28000});
    } else {
      await expect(page.getByText(/AI đang chạy trên máy bạn/)).toHaveCount(0);
    }
    if (scenario==='quiet') {
      // Require successful local inferences, not just the absence of requests.
      let samples=0;
      page.on('console',async msg=>{
        if (msg.type()!=='info' || !msg.text().includes('[proctor-input]')) return;
        const data=await msg.args()[1]?.jsonValue().catch(()=>null) as {stage?:string}|null;
        if (data?.stage==='screened_locally') samples++;
      });
      await expect.poll(()=>samples,{timeout:12000}).toBeGreaterThanOrEqual(4);
      await page.getByRole('radio').first().check();
      await expect.poll(()=>state.answers.length).toBe(1);
      await page.getByRole('button', { name: 'Câu tiếp theo' }).click();
      await expect(page.getByRole('heading', { name: 'Câu hỏi 2' })).toBeVisible();
      await submit(page);
      await expect.poll(()=>state.submits).toBe(1);
      await stopped(page);
      expect(uploads).toBe(0);
      expect(fullRecordings).toBe(0);
    } else {
      await expect.poll(()=>uploads,{timeout:12000}).toBeGreaterThanOrEqual(2);
      expect(state.violations).toEqual([]);
    }
  });
}

test('time up: an extension given in the last seconds keeps the attempt open', async ({ page }) => {
  const state = await setup(page, false);
  const old = Date.now() + 6000;
  state.deadline = new Date(old).toISOString();
  await page.goto(attemptPath);
  await expect(page.getByRole('heading', { name: 'Câu hỏi 1' })).toBeVisible();
  state.deadline = new Date(Date.now() + 600_000).toISOString();
  await page.waitForTimeout(Math.max(0, old - Date.now()) + 3000);
  expect(state.submits).toBe(0);
  await expect(page.getByRole('radio').first()).toBeEnabled();
});

test('client screening: a random server check gets frames even when nothing looks wrong', async ({ page }) => {
  test.setTimeout(65000);
  await setup(page);
  await page.addInitScript(() => sessionStorage.setItem('qa-plain', '1'));
  let uploads = 0;
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities', route => respond(route, { data: {
    enabled: true, frame_interval_ms: 250, client_screening: { version: 1, objects: true, gaze: false },
    spot_check_frames: Math.max(0, 3 - uploads),
  } }));
  await page.route('**/proctoring/sessions/attempt-ux/frame', route => {
    if (route.request().method() === 'POST') uploads++;
    return respond(route, { data: { processed: true } });
  });
  await enter(page);
  await expect(page.getByText(/AI đang chạy trên máy bạn/)).toHaveCount(0);
  await expect.poll(() => uploads, { timeout: 12000 }).toBe(3);
  // The burst ends by itself; the browser then goes back to local screening.
  await page.waitForTimeout(3000);
  expect(uploads).toBe(3);
});

test('client screening switches back to quiet after checking a recorded head turn', async ({page})=>{
  test.setTimeout(65000);
  const fs = await import('node:fs');
  const folder = 'lich su train/lich su train lan3/screenshots_gaze/';
  const neutral = folder+'manual_20261103_111224.jpg';
  const turn = folder+'alert_QUAY_SANG_PHAI_20261103_102611.jpg';
  test.skip(!fs.existsSync(neutral) || !fs.existsSync(turn),'Local prerecorded QA samples required');
  await setup(page);
  // Replace the synthetic camera scene only. Never open a physical camera.
  await page.addInitScript(({front,away})=>{
    const original=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia=async constraints=>{
      if (!constraints?.video) return original(constraints);
      const images=[new Image(),new Image()];
      images[0].src=front; images[1].src=away;
      await Promise.all(images.map(i=>i.decode()));
      const canvas=Object.assign(document.createElement('canvas'),{width:640,height:480});
      const ctx=canvas.getContext('2d')!;
      const draw=()=>ctx.drawImage(images[sessionStorage.getItem('qa-turn')==='yes'?1:0],0,0,640,480);
      draw();
      const stream=canvas.captureStream(10), timer=setInterval(draw,100);
      stream.getVideoTracks()[0].addEventListener('ended',()=>clearInterval(timer),{once:true});
      return stream;
    };
  },{front:'data:image/jpeg;base64,'+fs.readFileSync(neutral,'base64'),away:'data:image/jpeg;base64,'+fs.readFileSync(turn,'base64')});
  let uploads=0,quiet=0;
  page.on('console',async msg=>{
    if (msg.type()!=='info' || !msg.text().includes('[proctor-input]')) return;
    const data=await msg.args()[1]?.jsonValue().catch(()=>null) as {stage?:string}|null;
    if (data?.stage==='screened_locally') quiet++;
  });
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities',route=>respond(route,{data:{
    enabled:true,frame_interval_ms:200,diagnostics_enabled:true,
    client_screening:{version:1,objects:true,gaze:true},
    gaze_calibration:{status:'READY',valid_frames:15,required_frames:15},
  }}));
  await page.route('**/proctoring/sessions/attempt-ux/frame',route=>{
    if (route.request().method()==='POST') uploads++;
    return respond(route,{data:{processed:true}});
  });
  await enter(page);
  await expect.poll(()=>quiet,{timeout:30000}).toBeGreaterThanOrEqual(9);
  expect(uploads).toBe(0);
  await page.evaluate(()=>sessionStorage.setItem('qa-turn','yes'));
  await expect.poll(()=>uploads).toBeGreaterThanOrEqual(3);
  await page.evaluate(()=>sessionStorage.removeItem('qa-turn'));
  const before=quiet;
  await expect.poll(()=>quiet).toBeGreaterThanOrEqual(before+4);
  const after=uploads;
  await expect.poll(()=>quiet).toBeGreaterThanOrEqual(before+8);
  expect(uploads).toBe(after);
});

test('sustained left and right head turns warn locally and merge only the matching server direction', async ({page}) => {
  const state = await setup(page);
  await page.route('**/proctor-v1/worker.js*', route => route.fulfill({
    contentType:'text/javascript',
    body:`let start;
      onmessage=({data})=>{
        data.bitmap?.close();
        if (data.config) return postMessage({ready:true});
        start ??= performance.now();
        const elapsed = performance.now() - start;
        const head = elapsed < 3600 ? 'HEAD_LEFT' : 'HEAD_RIGHT';
        const face = {status: elapsed % 1100 < 260 ? 'eyes' : 'detected', bbox:[.35,.15,.65,.65]};
        const preview = {face,head,eyes:'GAZE_LEFT'};
        postMessage({earlyFace:preview});
        postMessage({candidate:true,preview});
      }`,
  }));
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities', route => respond(route,{data:{
    enabled:true, frame_interval_ms:200, client_screening:{version:1,objects:true,gaze:true},
    gaze_calibration:{status:'READY',valid_frames:15,required_frames:15},
  }}));
  let saved = false;
  await page.route('**/proctoring/sessions/attempt-ux/frame', route => respond(route,{data:{processed:true,warnings_changed:saved}}));
  await page.route('**/proctoring/sessions/attempt-ux/warnings', route => respond(route,{data:saved?[{
    id:'left', event_type:'head_turned', direction_label:'Quay đầu sang trái',
    occurred_at:new Date().toISOString(), occurrence_count:1,
  }]:[]}));
  await enter(page);
  const dialog = page.getByRole('dialog',{name:'Cảnh báo giám sát'});
  await expect(dialog).toContainText('Quay đầu sang trái');
  await expect(dialog).toContainText('Chưa có xác nhận từ máy chủ');
  await expect(dialog).toContainText('Quay đầu sang phải');
  await expect(dialog).toContainText('Tổng số cảnh báo: 2');
  saved = true;
  await expect(dialog).toContainText('Tổng số cảnh báo: 2');
  await expect(dialog.getByText('Quay đầu sang trái',{exact:true})).toHaveCount(1);
  await expect(dialog.getByText('Quay đầu sang phải',{exact:true})).toHaveCount(1);
  await expect(dialog.getByText(/Chưa có xác nhận từ máy chủ/)).toHaveCount(1);
  await dialog.getByRole('button',{name:'Đã hiểu, tiếp tục làm bài'}).click();
  await page.waitForTimeout(2300);
  await expect(dialog).toHaveCount(0);
  expect(state.violations).toEqual([]);
});

test('downward head and eye reminders are independent and only matching receipts replace them', async ({page}) => {
  const state=await setup(page);
  await page.route('**/proctor-v1/worker.js*', route=>route.fulfill({
    contentType:'text/javascript',
    body:`let start;
      onmessage=({data})=>{
        data.bitmap?.close();
        if (data.config) return postMessage({ready:true});
        start ??=performance.now();
        const t=performance.now()-start;
        const nod=t<3400;
        const face={status:nod?'eyes':'detected',bbox:[.35,.15,.65,.65]};
        const preview={face,head:nod?'HEAD_DOWN':'HEAD_NEUTRAL',eyes:nod?undefined:'GAZE_DOWN'};
        postMessage({earlyFace:preview});
        postMessage({candidate:true,preview});
      }`,
  }));
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities',route=>respond(route,{data:{
    enabled:true,frame_interval_ms:200,client_screening:{version:1,objects:true,gaze:true},
    gaze_calibration:{status:'READY',valid_frames:15,required_frames:15},
  }}));
  let saved=false;
  await page.route('**/proctoring/sessions/attempt-ux/frame',route=>respond(route,{data:{processed:true,warnings_changed:saved}}));
  await page.route('**/proctoring/sessions/attempt-ux/warnings',route=>respond(route,{data:saved?[
    {id:'nod',event_type:'head_turned',direction_label:'Cúi đầu xuống',occurred_at:new Date().toISOString(),occurrence_count:1},
    {id:'look-up',event_type:'gaze_away',direction_label:'Nhìn lên trên',occurred_at:new Date().toISOString(),occurrence_count:1},
  ]:[]}));
  await enter(page);
  const dialog=page.getByRole('dialog',{name:'Cảnh báo giám sát'});
  await expect(dialog).toContainText('Cúi đầu xuống');
  await expect(dialog).not.toContainText('Nhìn xuống dưới');
  await expect(dialog).toContainText('Nhìn xuống dưới');
  await expect(dialog.getByText(/Chưa có xác nhận từ máy chủ/)).toHaveCount(2); // Head down (with hidden eyes), then eyes down.
  saved=true;
  await expect(dialog).toContainText('Nhìn lên trên');
  await expect(dialog.getByText('Cúi đầu xuống',{exact:true})).toHaveCount(1);
  await expect(dialog.getByText('Nhìn xuống dưới',{exact:true})).toHaveCount(1);
  await expect(dialog.getByText(/Chưa có xác nhận từ máy chủ/)).toHaveCount(1);
  await dialog.getByRole('button',{name:'Đã hiểu, tiếp tục làm bài'}).click();
  await page.waitForTimeout(2200);
  await expect(dialog).toHaveCount(0);
  expect(state.violations).toEqual([]);
});

test('face absence shows a local warning in 2-3s while server verification is pending', async ({page}) => {
  test.setTimeout(65000);
  const state = await setup(page);
  await page.addInitScript(() => {
    sessionStorage.setItem('qa-plain', '1');
    const observer = new MutationObserver(() => {
      if (!performance.getEntriesByName('first-missing').length &&
          document.querySelector('.camera-direction')?.textContent?.includes('Không thấy mặt')) {
        performance.mark('first-missing');
      }
      if (document.querySelector('[role="dialog"]')?.textContent?.includes('Camera không thấy khuôn mặt')) {
        performance.mark('local-reminder');
        observer.disconnect();
      }
    });
    observer.observe(document, {subtree:true, childList:true, characterData:true});
  });
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities', route => respond(route, {data:{
    enabled:true, frame_interval_ms:200, client_screening:{version:1,objects:true,gaze:true},
    gaze_calibration:{status:'READY',valid_frames:15,required_frames:15},
  }}));
  let saved = false, uploads = 0;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/proctoring/sessions/attempt-ux/frame', async route => {
    uploads++;
    await held;
    await respond(route, {data:{processed:true,warnings_changed:true}});
  });
  await page.route('**/proctoring/sessions/attempt-ux/warnings', route => respond(route,{data:saved?[{
    id:'absent',event_type:'face_not_detected',occurred_at:new Date().toISOString(),occurrence_count:1,
  }]:[]}));
  const dialog = page.getByRole('dialog', {name:'Cảnh báo giám sát'});
  try {
    await enter(page);
    await expect(dialog).toContainText('Camera không thấy khuôn mặt trong 2 giây', {timeout:30000});
    await expect(dialog).toContainText('Tổng số cảnh báo: 1');
    const elapsed = await page.evaluate(() => Math.round(
      performance.measure('absence-delay','first-missing','local-reminder').duration));
    console.log('Face loss to local warning (ms)', elapsed);
    // DOM paint of the first preview can trail its camera capture slightly.
    expect(elapsed).toBeGreaterThanOrEqual(1800);
    expect(elapsed).toBeLessThanOrEqual(3000);
    expect(uploads).toBe(1);
    saved = true;
  } finally { release(); }
  await expect(dialog).toContainText('Không phát hiện khuôn mặt');
  await expect(dialog).not.toContainText('Chưa có xác nhận từ máy chủ');
  await expect(dialog).toContainText('Tổng số cảnh báo: 1');
  await dialog.getByRole('button',{name:'Đã hiểu, tiếp tục làm bài'}).click();
  await page.waitForTimeout(2400);
  await expect(dialog).toHaveCount(0);
  expect(state.violations).toEqual([]);
});

test('held phone shows local warning then replaces it with one recorded warning without penalty', async ({page})=>{
  const state=await setup(page);
  await page.route('**/proctor-v1/worker.js*',route=>route.fulfill({
    contentType:'text/javascript',
    body:"let i=0;onmessage=({data})=>{data.bitmap?.close();postMessage(data.config?{ready:true}:{candidate:true,preview:{boxes:[],reminders:['phone'],phoneReminder:++i===4}})}",
  }));
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities',route=>respond(route,{data:{
    enabled:true,frame_interval_ms:250,client_screening:{version:1,objects:true,gaze:false},
  }}));
  let saved=false;
  await page.route('**/proctoring/sessions/attempt-ux/frame',route=>respond(route,{data:{processed:true,warnings_changed:saved}}));
  await page.route('**/proctoring/sessions/attempt-ux/warnings',route=>respond(route,{data:saved?[{
    id:'phone-torso',event_type:'object_phone',occurred_at:new Date().toISOString(),occurrence_count:1,suspected:true,
  }]:[]}));
  await enter(page);
  const dialog=page.getByRole('dialog',{name:'Cảnh báo giám sát'});
  await expect(dialog).toContainText('Chưa có xác nhận từ máy chủ');
  await expect(dialog).toContainText('Tổng số cảnh báo: 1');
  await expect(dialog.getByRole('button',{name:'Báo giám sát sai'})).toBeDisabled();
  saved=true;
  await expect(dialog).toContainText('Đã ghi nhận hình ảnh nghi có điện thoại');
  await expect(dialog.getByRole('button',{name:'Báo giám sát sai'})).toBeEnabled();
  await expect(dialog.getByText(/Tổng số cảnh báo: 1/)).toHaveCount(1);
  await expect(dialog).not.toContainText('Chưa có xác nhận từ máy chủ');
  await expect(dialog).toContainText('Đã tính vào số cảnh báo của bài thi');
  await dialog.getByRole('button',{name:'Đã hiểu, tiếp tục làm bài'}).click();
  await expect(dialog).toHaveCount(0);
  expect(state.violations).toEqual([]);
});

test('book, headphone, laptop, watch and extra person are each sent once by the browser', async ({page})=>{
  await setup(page);
  const kinds=['object_book','object_headphone','object_laptop','object_smartwatch','person_in_background'];
  await page.route('**/proctor-v1/worker.js*',route=>route.fulfill({
    contentType:'text/javascript',
    body:`let i=0;onmessage=({data})=>{data.bitmap?.close();postMessage(data.config?{ready:true}:{candidate:true,preview:{boxes:[],objectReminders:++i===3?${JSON.stringify([...kinds,'unknown_kind'])}:[]}})}`,
  }));
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities',route=>respond(route,{data:{
    enabled:true,frame_interval_ms:250,client_screening:{version:1,objects:true,gaze:false},
  }}));
  const uploads: string[]=[];
  await page.route('**/proctoring/sessions/attempt-ux/frame',route=>{
    uploads.push(route.request().postData() ?? '');
    return respond(route,{data:{processed:true}});
  });
  await page.route('**/proctoring/sessions/attempt-ux/warnings',route=>respond(route,{data:[]}));
  const sent: string[]=[];
  await page.route('**/proctoring/sessions/attempt-ux/reminders',route=>{
    sent.push(route.request().postDataJSON().kind);
    return respond(route,{data:{locked:false}});
  });
  await enter(page);
  const dialog=page.getByRole('dialog',{name:'Cảnh báo giám sát'});
  await expect(dialog).toContainText('Có thêm người trong khung hình');
  await expect.poll(()=>[...sent].sort()).toEqual([...kinds].sort());
  await page.waitForTimeout(1500);
  expect(sent).toHaveLength(kinds.length);
  await expect.poll(()=>uploads.some(body=>body.includes('name="screened"'))).toBe(true);
});

test('local object advice stays visible during slow server calibration without a penalty', async ({page})=>{
  const state=await setup(page);
  await page.route('**/proctor-v1/worker.js*',route=>route.fulfill({
    contentType:'text/javascript',
    body:"onmessage=({data})=>{data.bitmap?.close();postMessage(data.config?{ready:true}:{candidate:true,preview:{boxes:[],reminders:['book'],head:'HEAD_NEUTRAL',eyes:'GAZE_DOWN'}})}",
  }));
  await page.route('**/proctoring/sessions/attempt-ux/input-capabilities',route=>respond(route,{data:{
    enabled:true,frame_interval_ms:200,client_screening:{version:1,objects:true,gaze:true},
    gaze_calibration:{status:'COLLECTING',valid_frames:0,required_frames:15},
  }}));
  let uploads=0;
  await page.route('**/proctoring/sessions/attempt-ux/frame',async route=>{
    uploads++;
    await new Promise(resolve=>setTimeout(resolve,3500));
    await respond(route,{data:{processed:true}});
  });
  await enter(page);
  await expect(page.getByTestId('camera-live-prompt')).toContainText('Camera nghi có sách');
  await expect(page.getByLabel('Hướng hiện tại')).toContainText('Mắt nhìn xuống');
  await expect.poll(()=>uploads).toBeGreaterThan(0);
  await expect(page.getByTestId('student-warning-overlay')).toHaveCount(0);
  await page.getByRole('radio').first().check();
  expect(state.violations).toEqual([]);
});

test('session renewal: expired access retries the same answer and submits once', async ({ page }) => {
  const state = await setup(page, false);
  const refreshes: string[] = [];
  await page.route('**/api/v1/auth/refresh', async route => {
    if (route.request().method() === 'OPTIONS') return respond(route, {});
    expect(route.request().headers().authorization).toBeUndefined();
    const id = route.request().postDataJSON().user_id;
    expect(id).toBe('11111111-1111-4111-8111-111111111111');
    refreshes.push(id);
    return respond(route, { user: { id }, access_token: 'mock-access-' + refreshes.length });
  });
  const writes: string[] = [];
  await page.route('**/api/v1/attempts/attempt-ux/answers', async route => {
    if (route.request().method() === 'OPTIONS') return respond(route, {});
    writes.push(route.request().postData()!);
    if (writes.length === 1) return respond(route, { error: { code: 'UNAUTHORIZED' } }, 401);
    expect(route.request().headers().authorization).toBe('Bearer mock-access-2');
    return route.fallback();
  });
  await page.goto(attemptPath);
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem('ai-proctoring-access-token'))).toBe('mock-access-1');
  await page.locator('.answer-option').first().click();
  await expect.poll(() => state.answers.length).toBe(1);
  expect(writes).toHaveLength(2);
  expect(writes[0]).toBe(writes[1]);
  expect(refreshes).toHaveLength(2);
  await submit(page);
  await expect.poll(() => state.submits).toBe(1);
});

test('session renewal: unsaved answer prevents submission and reconnect flushes the latest choice', async ({ page }) => {
  const state = await setup(page, false);
  let offline = true;
  await page.route('**/api/v1/attempts/attempt-ux/answers', route =>
    offline ? route.abort('internetdisconnected') : route.fallback());
  await page.goto(attemptPath);
  await page.locator('.answer-option').first().click();
  await expect(page.getByRole('button', {name: 'Thử lưu lại'})).toBeVisible();
  await page.locator('.answer-option').nth(1).click();
  await submit(page);
  await expect(page.getByText(/Chưa nộp bài vì còn đáp án/)).toBeVisible();
  expect(state.submits).toBe(0);
  offline = false;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await expect.poll(() => state.answers.length).toBe(1);
  expect(state.answers[0].answer_content).toBe('B');
  await page.getByRole('button', { name: 'Thử lại', exact: true }).click();
  await expect.poll(() => state.submits).toBe(1);
});

test('session renewal: visible tab renews before the hour without a page reload', async ({ page }) => {
  const state = await setup(page, false);
  state.deadline = new Date(Date.now() + 2 * 3600_000).toISOString();
  let renewals = 0;
  await page.route('**/api/v1/auth/refresh', async route => {
    if (route.request().method() === 'OPTIONS') return respond(route, {});
    const id = route.request().postDataJSON().user_id;
    const exp = Math.floor(Date.now()/1000) + (++renewals * 3600);
    const body = Buffer.from(JSON.stringify({ sub: id, exp, ver: 0 })).toString('base64url');
    return respond(route, { user: { id }, access_token: 'fixture.' + body + '.fixture' });
  });
  await page.goto(attemptPath);
  await expect(page.locator('.answer-option').first()).toBeVisible();
  await expect.poll(() => renewals).toBe(1);
  await page.evaluate(() => {
    const old = Date.now.bind(Date);
    Date.now = () => old() + 56 * 60_000;
    document.dispatchEvent(new Event('visibilitychange'));
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await expect.poll(() => renewals).toBe(2);
  await page.locator('.answer-option').first().click();
  await expect.poll(() => state.answers.length).toBe(1);
  expect(renewals).toBe(2);
});

test('session renewal: a tab never replays an answer under another user', async ({ page }) => {
  const state = await setup(page, false);
  await page.goto(attemptPath);
  await expect(page.locator('.answer-option').first()).toBeVisible();
  await page.route('**/api/v1/auth/refresh', route => respond(route, { user: { id: 'different' }, access_token: 'different-user' }));
  let writes = 0;
  await page.route('**/api/v1/attempts/attempt-ux/answers', route => {
    if (route.request().method() !== 'OPTIONS') writes++;
    return respond(route, { error: {code: 'UNAUTHORIZED'} }, 401);
  });
  await page.locator('.answer-option').first().click();
  await expect(page.getByRole('button', {name: 'Thử lưu lại'})).toBeVisible();
  expect(writes).toBe(1);
  expect(state.answers.length).toBe(0);
  expect(await page.evaluate(() => sessionStorage.getItem('ai-proctoring-access-token'))).not.toBe('different-user');
});

test('session renewal: expired tab restores after a transient network failure', async ({ page }) => {
  await setup(page, false);
  let checks = 0, refreshes = 0;
  await page.route('**/api/v1/auth/me', async route => {
    if (route.request().method() === 'OPTIONS') return respond(route, {});
    checks++;
    if (checks === 1) return route.abort('failed');
    if (route.request().headers().authorization !== 'Bearer recovered-access') {
      return respond(route, { error: { code: 'UNAUTHORIZED' } }, 401);
    }
    return route.fallback();
  });
  await page.route('**/api/v1/auth/refresh', async route => {
    if (route.request().method() === 'OPTIONS') return respond(route, {});
    refreshes++;
    const id = route.request().postDataJSON().user_id;
    return respond(route, { user: { id }, access_token: 'recovered-access' });
  });
  await page.goto(attemptPath);
  await expect(page.getByText(/Đang kết nối lại để khôi phục/)).toBeVisible();
  await expect(page.locator('.answer-option').first()).toBeVisible({ timeout: 15000 });
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem('ai-proctoring-access-token'))).toBe('recovered-access');
  expect(refreshes).toBe(1);
  await expect(page).toHaveURL(new RegExp(attemptPath + '$'));
});


test('session renewal: 12 hours with 13 renewals, latest answer saved and submitted once', async ({ page }) => {
  const state = await setup(page, false);
  state.deadline = new Date(Date.now() + 13 * 3600_000).toISOString();
  let step = 0;
  let latest = '';
  let renewals = 0;
  const base = Date.now();
  await page.route('**/api/v1/auth/refresh', async route => {
    if (route.request().method() === 'OPTIONS') return respond(route, {});
    expect(route.request().headers().authorization).toBeUndefined();
    const id = route.request().postDataJSON().user_id;
    const exp = Math.floor((base + (step + 60) * 60_000) / 1000);
    const body = Buffer.from(JSON.stringify({ sub: id, exp, ver: 0 })).toString('base64url');
    latest = 'fixture.' + body + '.fixture';
    renewals++;
    return respond(route, { user: { id }, access_token: latest });
  });
  for (const suffix of ['answers', 'submit']) {
    await page.route('**/api/v1/attempts/attempt-ux/' + suffix, route => {
      if (route.request().method() !== 'OPTIONS') {
        expect(route.request().headers().authorization).toBe('Bearer ' + latest);
      }
      return route.fallback();
    });
  }
  await page.goto(attemptPath);
  await expect(page.locator('.answer-option').first()).toBeVisible();
  await expect.poll(() => renewals).toBe(1);
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem('ai-proctoring-access-token'))).toBe(latest);
  for (let count = 1; count <= 13; count++) {
    step = count * 55;
    await page.evaluate(now => {
      Date.now = () => now;
      document.dispatchEvent(new Event('visibilitychange'));
      window.dispatchEvent(new Event('pageshow'));
    }, base + step * 60_000 + 500);
    await expect.poll(() => renewals).toBe(count + 1);
    await expect.poll(() => page.evaluate(() => sessionStorage.getItem('ai-proctoring-access-token'))).toBe(latest);
    await page.locator('.answer-option').nth((count - 1) % 2).click();
    await expect.poll(() => state.answers.length).toBe(count);
  }
  expect(state.answers[12].answer_content).toBe('A');
  await page.evaluate(now => { Date.now = () => now; }, base + 720 * 60_000);
  await submit(page);
  await expect.poll(() => state.submits).toBe(1);
  expect(renewals).toBe(14);
});

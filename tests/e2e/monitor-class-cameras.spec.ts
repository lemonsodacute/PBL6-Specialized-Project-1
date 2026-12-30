import { expect, test, type Page, type WebSocketRoute } from '@playwright/test';
import { uiSession } from './ui-fixtures';

const examId = '33333333-3333-4333-8333-333333333333';
const attemptId = (index: number) => `22222222-2222-4222-8222-${String(index).padStart(12, '0')}`;
type Signal = { type: string; payload?: RTCSessionDescriptionInit | RTCIceCandidateInit; purpose?: string };
declare global {
  interface Window {
    cameraTest: { deviceRequests: number; peers: Map<string, { peer: RTCPeerConnection; stream: MediaStream; timer: number; candidates: RTCIceCandidateInit[] }> };
    sendTestCameraSignal: (id: string, message: Signal) => Promise<void>;
    receiveTestCameraSignal: (id: string, message: Signal) => Promise<void>;
  }
}

async function setup(page: Page, count = 3, direct = false) {
  await uiSession(page, 'teacher');
  const now = Date.now();
  const exam = { id: examId, title: 'Giám sát lớp Kiểm thử phần mềm', status: 'ongoing', start_time: new Date(now - 60_000).toISOString(), end_time: new Date(now + 3_600_000).toISOString() };
  const rows = Array.from({ length: count }, (_, index) => ({ id: attemptId(index + 1), status: 'in_progress', student: { full_name: ['Nguyễn Minh An', 'Trần Bảo Châu', 'Lê Quang Huy'][index] ?? `Sinh viên ${index + 1}`, student_code: `SV${String(index + 1).padStart(3, '0')}` } }));
  const state = { rows, rosterError: false, offers: [] as { id: string; message: Signal }[], sockets: new Map<string, WebSocketRoute>(), requests: [] as URL[],
    feedRequests: 0, healthRequests: 0, feedGate: null as Promise<void> | null, cameraGate: null as Promise<void> | null,
    activeFeeds: 0, maxActiveFeeds: 0, activeCameras: 0, maxActiveCameras: 0,
    globalSocket: undefined as WebSocketRoute | undefined, examSocket: undefined as WebSocketRoute | undefined };
  const headers = { 'access-control-allow-origin': process.env.PLAYWRIGHT_BASE_URL ?? 'http://localhost:3000', 'access-control-allow-credentials': 'true', 'access-control-allow-headers': 'authorization,content-type', 'access-control-allow-methods': 'GET,OPTIONS' };
  await page.route(`**/api/v1/exams/${examId}`, route => route.fulfill({ headers, json: { data: exam } }));
  await page.route('**/api/v1/config/webrtc', route => route.fulfill({ headers, json: { data: { ice_servers: [] } } }));
  await page.route('**/api/v1/attempts?**', async route => {
    const url = new URL(route.request().url()); state.requests.push(url);
    const camera = url.searchParams.get('status') === 'in_progress';
    if (camera) {
      state.activeCameras++; state.maxActiveCameras = Math.max(state.maxActiveCameras, state.activeCameras);
      if (state.cameraGate) await state.cameraGate;
      state.activeCameras--;
    }
    if (url.searchParams.get('status') === 'in_progress' && state.rosterError) return route.fulfill({ status: 503, headers, json: { error: { message: 'Unavailable' } } });
    const limit = Number(url.searchParams.get('limit') ?? 30), offset = (Number(url.searchParams.get('page') ?? 1) - 1) * limit;
    return route.fulfill({ headers, json: { data: state.rows.slice(offset, offset + limit), meta: { total: state.rows.length, page: offset / limit + 1, limit } } });
  });
  await page.route('**/api/v1/proctoring/**', async route => {
    const health = new URL(route.request().url()).pathname.endsWith('/health');
    if (route.request().method() === 'GET') { if (health) state.healthRequests++; else state.feedRequests++; }
    if (!health) {
      state.activeFeeds++; state.maxActiveFeeds = Math.max(state.maxActiveFeeds, state.activeFeeds);
      if (state.feedGate) await state.feedGate;
      state.activeFeeds--;
    }
    return route.fulfill({ headers, json: health
    ? { data: { modules: [], simulator_enabled: false } }
    : { data: [], meta: { total: 0, page: 1, limit: 30, summary: { total: 0, new: 0, reviewed: 0, dismissed: 0, confirmed: 0, high_priority: 0, total_students: count, taking: count, submitted: 0 }, exam } } });
  });
  await page.routeWebSocket('**/api/v1/proctoring/ws', socket => { state.globalSocket = socket; socket.onMessage(() => socket.send(JSON.stringify({ type: 'ready' }))); });
  await page.routeWebSocket('**/api/v1/ws/monitor/**', socket => { state.examSocket = socket; socket.onMessage(() => socket.send(JSON.stringify({ type: 'ready' }))); });
  await page.exposeFunction('sendTestCameraSignal', (id: string, message: Signal) => state.sockets.get(id)?.send(JSON.stringify(message)));
  await page.addInitScript(() => {
    window.cameraTest = { deviceRequests: 0, peers: new Map() };
    navigator.mediaDevices.getUserMedia = async () => { window.cameraTest.deviceRequests++; throw new DOMException('Teacher devices are disabled in this test', 'NotAllowedError'); };
    window.receiveTestCameraSignal = async (id, message) => {
      const existing = window.cameraTest.peers.get(id);
      if (message.type === 'call-end') {
        if (existing) { clearInterval(existing.timer); existing.peer.close(); existing.stream.getTracks().forEach(track => track.stop()); window.cameraTest.peers.delete(id); }
        return;
      }
      if (message.type === 'ice-candidate') {
        if (existing?.peer.remoteDescription) await existing.peer.addIceCandidate(message.payload as RTCIceCandidateInit);
        else existing?.candidates.push(message.payload as RTCIceCandidateInit);
        return;
      }
      if (message.type !== 'offer') return;
      const canvas = Object.assign(document.createElement('canvas'), { width: 640, height: 480 });
      const context = canvas.getContext('2d')!;
      const draw = () => { context.fillStyle = '#163d49'; context.fillRect(0, 0, 640, 480); context.fillStyle = '#ffffff'; context.font = '26px sans-serif'; context.fillText(`TEST CAMERA ${id.slice(-3)}`, 175, 240); };
      draw(); const stream = canvas.captureStream(10), peer = new RTCPeerConnection({ iceServers: [] });
      const entry = { peer, stream, timer: window.setInterval(draw, 100), candidates: [] as RTCIceCandidateInit[] };
      window.cameraTest.peers.set(id, entry);
      stream.getTracks().forEach(track => peer.addTrack(track, stream));
      peer.onicecandidate = event => { if (event.candidate) void window.sendTestCameraSignal(id, { type: 'ice-candidate', payload: event.candidate.toJSON() }); };
      await peer.setRemoteDescription(message.payload as RTCSessionDescriptionInit);
      for (const candidate of entry.candidates.splice(0)) await peer.addIceCandidate(candidate);
      await peer.setLocalDescription(await peer.createAnswer());
      await window.sendTestCameraSignal(id, { type: 'answer', payload: peer.localDescription!.toJSON() });
    };
  });
  await page.routeWebSocket('**/api/v1/ws/call/**', socket => {
    const id = new URL(socket.url()).pathname.split('/').pop()!;
    state.sockets.set(id, socket);
    socket.onMessage(async raw => {
      const message = JSON.parse(String(raw)) as Signal;
      if (message.type === 'offer') state.offers.push({ id, message });
      await page.evaluate(({ id, message }) => window.receiveTestCameraSignal(id, message), { id, message }).catch(() => undefined);
    });
    socket.onClose(() => { if (state.sockets.get(id) === socket) state.sockets.delete(id); });
  });
  await page.goto(`/dashboard/monitor/${examId}${direct ? '?view=class' : ''}`);
  await expect(page.getByRole('heading', { name: 'Camera giám sát', exact: true })).toBeVisible({ timeout: 45_000 });
  return state;
}

test('class shortcut opens active cameras and stopping the view releases the grid', async ({ page }) => {
  await setup(page, 3, true);
  const all = page.getByRole('button', { name: /Xem đồng thời cả lớp/ });
  await expect(all).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('[data-camera-attempt]')).toHaveCount(3);
  await page.getByRole('button', { name: 'Dừng xem camera' }).click();
  await expect(page.locator('[data-camera-attempt]')).toHaveCount(0);
  await expect(all).toHaveAttribute('aria-pressed', 'false');
});

test('AI update bursts do not flood roster or health APIs and other exams do not refresh this page', async ({ page }) => {
  const state = await setup(page);
  await page.getByRole('button', { name: /Xem từng sinh viên/ }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Realtime đã kết nối' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Làm mới danh sách' })).toBeEnabled();
  // Measure request counts over a bounded event burst after the initial snapshot.
  await page.waitForTimeout(1000);
  const before = { feed: state.feedRequests, health: state.healthRequests, roster: state.requests.length };
  for (let index = 0; index < 20; index++) {
    const event = JSON.stringify({ type: 'proctor_event_updated', data: { exam_id: examId, id: attemptId(1), is_simulated: false } });
    state.globalSocket!.send(event); state.examSocket!.send(event);
    await new Promise(resolve => setTimeout(resolve, 10));
  }
  await page.getByLabel('Tìm tên hoặc MSSV', { exact: true }).fill('nguyen');
  await expect(page.getByLabel('Tìm tên hoặc MSSV', { exact: true })).toHaveValue('nguyen');
  await expect.poll(() => state.feedRequests - before.feed).toBeGreaterThan(0);
  await page.waitForTimeout(900);
  expect(state.feedRequests - before.feed).toBeLessThanOrEqual(2);
  expect(state.requests.length - before.roster).toBeLessThanOrEqual(4); // sidebar + camera roster per batch
  expect(state.healthRequests - before.health).toBe(0);
  expect(state.requests.every(url => url.searchParams.get('compact') === 'true')).toBe(true);
  console.info(JSON.stringify({ burst: 20, feed: state.feedRequests - before.feed, roster: state.requests.length - before.roster, health: state.healthRequests - before.health }));
  const settled = { feed: state.feedRequests, roster: state.requests.length, health: state.healthRequests };
  state.globalSocket!.send(JSON.stringify({ type: 'proctor_event_updated', data: { exam_id: attemptId(999), id: attemptId(1) } }));
  await page.waitForTimeout(900);
  expect({ feed: state.feedRequests, roster: state.requests.length, health: state.healthRequests }).toEqual(settled);
});

test('slow API responses finish before one queued refresh instead of being restarted by AI updates', async ({ page }) => {
  const state = await setup(page);
  await page.getByRole('button', { name: /Xem từng sinh viên/ }).click();
  await expect(page.getByRole('button', { name: 'Làm mới danh sách' })).toBeEnabled();
  await page.waitForTimeout(1000);
  let releaseFeed!: () => void, releaseCamera!: () => void;
  state.feedGate = new Promise(resolve => { releaseFeed = resolve; });
  state.cameraGate = new Promise(resolve => { releaseCamera = resolve; });
  state.maxActiveFeeds = 0; state.maxActiveCameras = 0;
  const beforeFeed = state.feedRequests;
  const cameraRequests = () => state.requests.filter(url => url.searchParams.get('status') === 'in_progress').length;
  const beforeCamera = cameraRequests();
  try {
    await page.getByRole('button', { name: 'Làm mới giám sát', exact: true }).click();
    await expect.poll(() => state.activeFeeds).toBe(1);
    await expect.poll(() => state.activeCameras).toBe(1);
    for (let index = 0; index < 20; index++) {
      state.examSocket!.send(JSON.stringify({ type: 'proctor_event_updated', data: { exam_id: examId, id: attemptId(1) } }));
      await new Promise(resolve => setTimeout(resolve, 60));
    }
    await page.waitForTimeout(800);
    expect(state.feedRequests - beforeFeed).toBe(1);
    expect(cameraRequests() - beforeCamera).toBe(1);
    expect(state.maxActiveFeeds).toBe(1);
    expect(state.maxActiveCameras).toBe(1);
  } finally {
    state.feedGate = null; state.cameraGate = null; releaseFeed(); releaseCamera();
  }
  await expect.poll(() => state.feedRequests - beforeFeed).toBe(2);
  await expect.poll(() => cameraRequests() - beforeCamera).toBe(2);
  await expect(page.getByRole('button', { name: 'Làm mới danh sách' })).toBeEnabled();
});

test('whole-class cameras receive live video without teacher devices and retain the selected connection', async ({ page }, info) => {
  // Native video negotiation, layout capture and multiple connection lifecycles share this budget.
  test.setTimeout(90_000);
  const state = await setup(page);
  await expect(page.locator('[data-camera-attempt]')).toHaveCount(0);
  await page.getByRole('button', { name: /Xem đồng thời cả lớp/ }).click();
  const tiles = page.locator('[data-camera-attempt]');
  await expect(tiles).toHaveCount(3);
  for (const row of state.rows) {
    const tile = page.locator(`[data-camera-attempt="${row.id}"]`);
    await expect(tile).toContainText(row.student.full_name);
    await expect(tile).toContainText(row.student.student_code);
    await expect(tile.getByRole('status')).toHaveText('Đang trực tiếp');
    await expect.poll(() => tile.locator('video').evaluate(video => (video as HTMLVideoElement).videoWidth)).toBeGreaterThan(0);
  }
  expect(await page.evaluate(() => window.cameraTest.deviceRequests)).toBe(0);
  expect(state.offers.every(item => item.message.purpose === 'monitor' && (item.message.payload as RTCSessionDescriptionInit).sdp?.includes('a=recvonly') && !(item.message.payload as RTCSessionDescriptionInit).sdp?.includes('m=audio'))).toBe(true);
  const boxes = await tiles.evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().y));
  expect(new Set(boxes).size).toBe(1);
  await page.getByRole('heading', { name: 'Camera giám sát', exact: true }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath('class-cameras-desktop.png') });
  await page.getByRole('button', { name: 'Xem riêng Trần Bảo Châu', exact: true }).click();
  await expect(tiles).toHaveCount(1);
  await expect.poll(() => page.evaluate(() => window.cameraTest.peers.size)).toBe(1);
  expect(state.offers.filter(item => item.id === attemptId(2))).toHaveLength(1);
  await page.getByLabel('Tìm tên hoặc MSSV', { exact: true }).fill('le quang');
  await page.getByRole('combobox', { name: 'Chọn sinh viên', exact: true }).selectOption(attemptId(3));
  await expect(tiles).toContainText('Lê Quang Huy');
  await expect(tiles.getByRole('status')).toHaveText('Đang trực tiếp');
  await page.getByRole('button', { name: 'Dừng xem camera' }).click();
  await expect(tiles).toHaveCount(0);
  await expect.poll(() => state.sockets.size).toBe(0);
  await expect.poll(() => page.evaluate(() => window.cameraTest.peers.size)).toBe(0);
});

test('student picker includes later pages, roster refresh removes ended attempts, and failure is recoverable', async ({ page }) => {
  const state = await setup(page, 101);
  await page.getByRole('button', { name: /Xem từng sinh viên/ }).click();
  await expect(page.getByRole('status', { name: '' }).filter({ hasText: '101 sinh viên đang thi' })).toBeVisible();
  expect(state.requests.some(url => url.searchParams.get('status') === 'in_progress' && url.searchParams.get('page') === '2')).toBe(true);
  await page.getByLabel('Tìm tên hoặc MSSV', { exact: true }).fill('SV101');
  await page.getByRole('combobox', { name: 'Chọn sinh viên', exact: true }).selectOption(attemptId(101));
  const tile = page.locator('[data-camera-attempt]');
  await expect(tile.getByRole('status')).toHaveText('Đang trực tiếp');
  state.rosterError = true;
  await page.getByRole('button', { name: 'Làm mới danh sách' }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Chưa cập nhật được danh sách camera' })).toBeVisible();
  await expect(tile).toHaveCount(1);
  state.rosterError = false; state.rows = state.rows.filter(row => row.id !== attemptId(101));
  await page.getByRole('button', { name: 'Thử lại', exact: true }).click();
  await expect(tile).toHaveCount(0);
  await expect(page.getByText('Sinh viên này không còn đang làm bài. Hãy chọn sinh viên khác.')).toBeVisible();
  await expect.poll(() => state.sockets.size).toBe(0);
});

test('mobile camera cards show reconnect states and sidebar selection opens the named student', async ({ page }, info) => {
  await page.setViewportSize({ width: 375, height: 900 });
  const state = await setup(page, 2);
  await page.getByRole('button', { name: /Xem đồng thời cả lớp/ }).click();
  await expect(page.locator('[data-camera-attempt]').first().getByRole('status')).toHaveText('Đang trực tiếp');
  state.sockets.get(attemptId(1))!.send(JSON.stringify({ type: 'call-end' }));
  const first = page.locator(`[data-camera-attempt="${attemptId(1)}"]`);
  await expect(first).toContainText('Chưa có hình ảnh');
  await first.getByRole('button', { name: 'Kết nối lại' }).click();
  await expect(first.getByRole('status')).toHaveText('Đang trực tiếp');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await first.scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath('class-cameras-mobile.png') });
  await page.locator('summary').filter({ hasText: 'Phiên làm bài' }).click();
  await page.locator('li').filter({ has: page.getByRole('button', { name: /Trần Bảo Châu/ }) }).getByRole('button', { name: 'Xem camera', exact: true }).click();
  await expect(page.getByRole('button', { name: /Xem từng sinh viên/ })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('[data-camera-attempt]')).toHaveCount(1);
  await expect(page.getByRole('combobox', { name: 'Chọn sinh viên', exact: true })).toHaveValue(attemptId(2));
  await page.getByRole('button', { name: 'Dừng xem camera' }).click();
  await expect.poll(() => state.sockets.size).toBe(0);
});

test('the current exam title stays readable even when nobody is taking this particular exam', async ({page}) => {
  await setup(page, 0, true);
  const title = page.getByRole('heading',{name:'Giám sát lớp Kiểm thử phần mềm',level:1});
  await expect(title).toBeVisible();
  await expect(title).toHaveCSS('clip-path','none');
  expect((await title.boundingBox())?.width).toBeGreaterThan(100);
  await expect(page.getByText(/Chưa có sinh viên đang làm bài trong đề này/)).toBeVisible();
});

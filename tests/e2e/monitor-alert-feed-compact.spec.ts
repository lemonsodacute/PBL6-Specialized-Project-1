import { expect, test, type Page } from '@playwright/test';
import { uiSession } from './ui-fixtures';
import { readFileSync } from 'node:fs';

const examId = '33333333-3333-4333-8333-333333333333';
const attemptId = '22222222-2222-4222-8222-222222222222';
const student = { id: '44444444-4444-4444-8444-444444444444', full_name: 'Lê Nguyễn Châu Anh', student_code: '102230057' };
const baseTime = '2026-11-05T08:38:22Z';
const id = (n: number) => `55555555-5555-4555-8555-${String(n).padStart(12,'0')}`;

async function mockFeed(page: Page, locked = false) {
  await uiSession(page, 'teacher');
  const now = Date.now();
  const exam = {id:examId,title:'Kiểm thử luồng cảnh báo',status:'ongoing',
    start_time:new Date(now-60_000).toISOString(),end_time:new Date(now+3_600_000).toISOString()};
  const types = ['object_phone','object_book','face_not_detected'] as const;
  const events = types.map((type,index)=>({
    id:id(index+1),exam_id:examId,attempt_id:attemptId,student_id:student.id,student,
    source:'OBJECT',provider:'test_model',event_type:type,severity:index===2?'low':'medium',
    confidence:index===2?null:.67, max_confidence:index===2?null:.67,
    occurred_at:baseTime,received_at:baseTime,first_seen:baseTime,last_seen:baseTime,
    duration_ms:index===2?2100:6500,occurrence_count:1,
    message:'',metadata:null,evidence:null,has_snapshot:false,status:'NEW',is_simulated:false,
    reviewed_at:null,reviewed_by:null,review_note:null,review_version:0,
  }));
  const patches:string[] = [];
  const headers = {
    'access-control-allow-origin':process.env.PLAYWRIGHT_BASE_URL??'http://localhost:3000',
    'access-control-allow-credentials':'true',
    'access-control-allow-headers':'authorization,content-type',
    'access-control-allow-methods':'GET,POST,OPTIONS,PATCH',
  };
  await page.route(`**/api/v1/exams/${examId}`,route=>route.fulfill({headers,json:{data:exam}}));
  await page.route('**/api/v1/attempts?**',route=>route.fulfill({headers,json:{data:[{id:attemptId,student,status:locked?'terminated':'submitted',locked_by_policy:locked,started_at:baseTime}],meta:{total:1,page:1,limit:30}}}));
  await page.route('**/api/v1/proctoring/**',route=>{
    const request=route.request();const url=new URL(request.url()),pathname=url.pathname;
    if(request.method()==='OPTIONS')return route.fulfill({status:204,headers});
    if(pathname.endsWith('/health'))return route.fulfill({headers,json:{data:{modules:[],simulator_enabled:false,message:null}}});
    if(pathname.endsWith('/events'))return route.fulfill({headers,json:{
      data:events,meta:{total:events.length,page:1,limit:30,event_types:[...types],
        lock_reasons:locked && url.searchParams.get('attempt_id')===attemptId ? {
          attempt_id:attemptId,warning_count:3,threshold:3,locked_at:baseTime,source:'snapshot',
          items:[{event_id:id(3),event_type:types[2],count:2,first_seen:baseTime,last_seen:baseTime},
            {event_id:id(2),event_type:types[1],count:1,first_seen:baseTime,last_seen:baseTime}]
        } : null,
        summary:{total:events.length,new:events.filter(item=>item.status==='NEW').length,reviewed:0,dismissed:0,confirmed:0,high_priority:0,total_students:1,taking:0,submitted:1},exam}
    }});
    const event=events.find(item=>pathname.includes(item.id));
    if(event && request.method()==='PATCH') {
      const body=request.postDataJSON() as {status:string};
      patches.push(body.status);event.status=body.status;event.review_version++;
      return route.fulfill({headers,json:{data:{...event,history:[],exam}}});
    }
    if(event)return route.fulfill({headers,json:{data:{...event,history:[],exam}}});
    return route.fulfill({status:404,headers,json:{error:{message:'Not found'}}});
  });
  await page.routeWebSocket('**/api/v1/proctoring/ws',socket=>socket.onMessage(()=>socket.send(JSON.stringify({type:'ready'}))));
  await page.routeWebSocket('**/api/v1/ws/monitor/**',socket=>socket.onMessage(()=>socket.send(JSON.stringify({type:'ready'}))));
  return {events,patches};
}

for(const width of [1440,1024,390])test(`monitoring feed is compact and responsive at ${width}px`,async({page})=>{
  await page.setViewportSize({width,height:900});
  await mockFeed(page);
  await page.goto(`/dashboard/monitor/${examId}`);
  await expect(page.getByRole('heading',{name:'Luồng cảnh báo',exact:true})).toBeVisible({timeout:45_000});
  const rows=page.locator('[data-proctor-event]');
  await expect(rows).toHaveCount(3);
  const row=rows.first();
  await expect(row).toContainText('Lê Nguyễn Châu Anh');
  await expect(row).toContainText('102230057');
  await expect(row).toContainText('Phát hiện điện thoại');
  await expect(row).toContainText('Trung bình');
  await expect(row).toContainText('Độ tin cậy 67%');
  await expect(row).toContainText('6,5 giây');
  for(const label of ['Xem','Bỏ qua','Xác nhận'])await expect(row.getByRole('button',{name:label,exact:true})).toBeVisible();
  await expect.poll(async()=>row.evaluate(node=>Math.round(node.getBoundingClientRect().height)))
    .toBeLessThanOrEqual(width>=1200?112:width>=768?150:190);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width+1);
});

test('condensed monitoring row retains the existing review and detail actions',async({page})=>{
  await page.setViewportSize({width:1440,height:900});
  const {patches}=await mockFeed(page);
  await page.goto(`/dashboard/monitor/${examId}`);
  const row=page.locator(`[data-proctor-event="${id(1)}"]`);
  await expect(row).toBeVisible({timeout:45_000});
  await row.getByRole('button',{name:'Xem',exact:true}).click();
  const detail=page.getByRole('dialog',{name:'Chi tiết cảnh báo'});
  await expect(detail).toBeVisible();
  await detail.getByRole('button',{name:'Đóng',exact:true}).click();
  await expect(detail).toHaveCount(0);
  await row.getByRole('button',{name:'Bỏ qua',exact:true}).click();
  await expect.poll(()=>patches.includes('DISMISSED')).toBe(true);
  await expect(row).toContainText('Đã bỏ qua');
  await row.getByRole('button',{name:'Xác nhận',exact:true}).click();
  await expect.poll(()=>patches.includes('CONFIRMED')).toBe(true);
  await expect(row).toContainText('Đã xác nhận');
});

test('teacher feed and detail show exact gaze direction instead of generic event type', async ({ page }) => {
  const { events } = await mockFeed(page);
  Object.assign(events[0], { provider: 'local_gaze', source: 'FACE', event_type: 'gaze_away',
    message: 'Liếc mắt sang trái', metadata: { label: 'LIEC_SANG_TRAI' } });
  Object.assign(events[1], { provider: 'local_gaze', source: 'FACE', event_type: 'gaze_away',
    message: 'Liếc mắt sang phải', metadata: { label: 'LIEC_SANG_PHAI' } });
  await page.goto(`/dashboard/monitor/${examId}`);
  await expect(page.locator(`[data-proctor-event="${id(1)}"]`)).toContainText('Liếc mắt sang trái');
  const row = page.locator(`[data-proctor-event="${id(2)}"]`);
  await expect(row).toContainText('Liếc mắt sang phải');
  await row.getByRole('button', { name: 'Xem', exact: true }).click();
  await expect(page.getByRole('dialog', { name: 'Chi tiết cảnh báo' })).toContainText('Liếc mắt sang phải');
});

test('teacher reviews repeated short glances as medium separately from continuous high gaze', async ({ page }) => {
  const { events } = await mockFeed(page);
  const message = 'Nhìn lệch lặp lại cùng hướng: 4.2 giây, 3 lượt trong 30 giây. Hướng nổi bật: liếc mắt sang trái.';
  Object.assign(events[0], { provider: 'local_gaze', source: 'FACE', event_type: 'gaze_repeated',
    severity: 'medium', message, metadata: { label: 'LIEC_LAP_LAI', gaze_window: {
      window_seconds: 30, away_seconds: 4.2, glance_count: 3, dominant_direction: 'LIEC_SANG_TRAI',
      dominant_share: 1, dominant_glances: 3, reason: 'repeated_direction' } } });
  await page.goto(`/dashboard/monitor/${examId}`);
  const row = page.locator(`[data-proctor-event="${id(1)}"]`);
  await expect(row).toContainText(message);
  await expect(row).toContainText('Trung bình');
  await row.getByRole('button', { name: 'Xem', exact: true }).click();
  const detail = page.getByRole('dialog', { name: 'Chi tiết cảnh báo' });
  await expect(detail).toContainText(message);
  await expect(detail).toContainText('Trung bình');
});

for (const width of [1440, 390]) test(`teacher inspects private evidence and reopens a dismissed AI lock at ${width}px`, async ({ page }, testInfo) => {
  await page.setViewportSize({ width, height: 960 });
  const { events } = await mockFeed(page);
  const event = events[0];
  const samples = ['a'.repeat(32), 'b'.repeat(32)].map((sampleId, index) => ({ id: sampleId,
    timestamp: new Date(Date.parse(baseTime) + index*1000).toISOString(), width: 640, height: 480,
    bounding_boxes: [[.25, .2, .75, .8]], directions: [], expires_at: '2027-01-01T00:00:00Z' }));
  const lock = { threshold: 3, warning_count: 3, status: 'terminated', locked_by_policy: true,
    can_reopen: false, remaining_seconds_at_lock: 300, reason: 'REVIEW_WARNINGS' as string | null };
  Object.assign(event, { has_snapshot: true, evidence: { kind: 'metadata', snapshots: samples }, attempt_lock: lock });
  const requests: string[] = [];
  const headers = { 'access-control-allow-origin': process.env.PLAYWRIGHT_BASE_URL ?? 'http://localhost:3000',
    'access-control-allow-credentials': 'true', 'access-control-allow-headers': 'authorization,content-type',
    'access-control-allow-methods': 'GET,POST,PATCH,OPTIONS' };
  await page.route(`**/api/v1/proctoring/events/${event.id}**`, route => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    const url = new URL(route.request().url());
    if (url.pathname.endsWith('/evidence')) {
      requests.push(url.searchParams.get('sample_id') ?? '');
      return route.fulfill({ headers, contentType: 'image/png', body: readFileSync('tests/fixtures/proctor-evidence.png') });
    }
    if (route.request().method() === 'PATCH') {
      event.status = route.request().postDataJSON().status; event.review_version++;
      if (event.status === 'DISMISSED') { lock.warning_count = 0; lock.can_reopen = true; lock.reason = null; }
    }
    return route.fulfill({ headers, json: { data: { ...event, exam: { id: examId, title: 'Đề kiểm thử' }, history: [] } } });
  });
  let reopens = 0;
  await page.route(`**/api/v1/proctoring/sessions/${attemptId}/reopen`, route => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    reopens++; lock.status = 'in_progress'; lock.locked_by_policy = false; lock.can_reopen = false;
    return route.fulfill({ headers, json: { data: { status: 'in_progress' } } });
  });
  await page.goto(`/dashboard/monitor/${examId}`);
  await page.locator(`[data-proctor-event="${event.id}"]`).getByRole('button', { name: 'Xem', exact: true }).click();
  const detail = page.getByRole('dialog', { name: 'Chi tiết cảnh báo' });
  const image = detail.getByRole('img', { name: /^Ảnh bằng chứng:/ });
  await expect(image).toBeVisible();
  await expect.poll(() => image.evaluate(node => (node as HTMLImageElement).naturalWidth)).toBe(640);
  await expect(detail.getByRole('img', { name: 'Vùng AI phát hiện' })).toBeVisible();
  await detail.getByRole('checkbox', { name: 'Hiển thị vùng AI đánh dấu' }).uncheck();
  await expect(detail.getByRole('img', { name: 'Vùng AI phát hiện' })).toHaveCount(0);
  await detail.getByRole('button', { name: 'Ảnh tiếp' }).click();
  await expect.poll(() => requests.includes(samples[1].id)).toBe(true);
  await expect(detail.getByText('Ảnh 2/2', { exact: true })).toBeVisible();
  await expect(detail.getByRole('button', { name: 'Mở lại bài thi' })).toBeDisabled();
  await page.screenshot({ path: testInfo.outputPath('evidence-review.png') });
  await detail.getByRole('button', { name: 'Bỏ qua', exact: true }).click();
  await expect(detail.getByRole('button', { name: 'Mở lại bài thi' })).toBeEnabled();
  await detail.getByRole('button', { name: 'Mở lại bài thi' }).click();
  await expect(detail.getByRole('status')).toContainText('Bài thi đang cho phép làm bài.');
  expect(reopens).toBe(1);
});

test('missing evidence is explained without displaying a fabricated photograph', async ({ page }) => {
  await mockFeed(page);
  await page.goto(`/dashboard/monitor/${examId}`);
  await page.locator(`[data-proctor-event="${id(1)}"]`).getByRole('button', { name: 'Xem', exact: true }).click();
  const detail = page.getByRole('dialog', { name: 'Chi tiết cảnh báo' });
  await expect(detail).toContainText('Không thể khôi phục ảnh từ mô tả cảnh báo.');
  await expect(detail.getByRole('img', { name: /^Ảnh bằng chứng:/ })).toHaveCount(0);
});

for (const width of [1440,390]) test('lock reasons stay scoped to selected attempt at '+width+'px', async ({page}) => {
  await page.setViewportSize({width,height:900});
  await mockFeed(page,true);
  await page.goto('/dashboard/monitor/'+examId);
  if (width < 1024) await page.locator('summary').filter({hasText:'Phiên làm bài'}).click();
  await page.getByRole('button',{name:/Đã khóa bài/}).click();
  const panel=page.getByRole('region',{name:'Lý do khóa bài'});
  await expect(panel).toContainText('3/3 lần');
  await expect(panel.locator('li')).toHaveCount(2);
  await expect(panel.locator('li').first()).toContainText('Gộp 2 lần');
  await expect(panel).not.toContainText('điện thoại');
  await expect(page.getByText('Đã tính khi khóa',{exact:true})).toHaveCount(2);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  await panel.getByRole('button',{name:'Xem'}).first().click();
  const detail=page.getByRole('dialog',{name:'Chi tiết cảnh báo'});
  await expect(detail).toContainText('Không phát hiện khuôn mặt');
  await detail.getByRole('button',{name:'Đóng',exact:true}).click();
  await page.getByRole('button',{name:'Xem tất cả',exact:true}).click();
  await expect(panel).toHaveCount(0);
});

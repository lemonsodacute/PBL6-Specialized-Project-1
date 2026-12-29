import { expect,test,type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import {uiSession} from './ui-fixtures';
const examId='22222222-2222-4222-8222-222222222222',attemptId='33333333-3333-4333-8333-333333333333',eventId='44444444-4444-4444-8444-444444444444';
const cors={'access-control-allow-origin':'http://localhost:3000','access-control-allow-credentials':'true','access-control-allow-headers':'authorization,content-type','access-control-allow-methods':'GET,PATCH,OPTIONS'};
async function setup(page:Page, multipleAttempts = false){
  const state=await uiSession(page,'teacher');
  await page.routeWebSocket('**/api/v1/**', () => {});
  await page.context().addCookies([{ name: 'auth_token', value: `fixture.${Buffer.from(JSON.stringify({role:'teacher'})).toString('base64url')}.fixture`, url: process.env.PLAYWRIGHT_BASE_URL ?? 'http://localhost:3000' }]);
  const exam={id:examId,title:'Kiểm tra giữa kỳ Cơ sở dữ liệu',status:'closed',start_time:'2026-10-12T01:00:00Z',end_time:'2026-10-13T10:00:00Z',duration_minutes:45,teacher_name:'Giảng viên kiểm thử',classes:[{id:'class-1',name:'Cơ sở dữ liệu - Nhóm 1'}]};
  state.exams=[exam];
  const student={id:'student-1',full_name:'Nguyễn Minh Anh',student_code:'102220001'};
  const event={id:eventId,exam_id:examId,attempt_id:attemptId,student_id:student.id,student,source:'BROWSER',provider:'browser',event_type:'tab_switched',severity:'low',confidence:null,max_confidence:null,occurred_at:'2026-10-12T01:15:00Z',received_at:'2026-10-12T01:15:00Z',first_seen:'2026-10-12T01:15:00Z',last_seen:'2026-10-12T01:15:05Z',duration_ms:5000,occurrence_count:2,message:'Chuyển thẻ trình duyệt',metadata:null,evidence:null,has_snapshot:false,status:'NEW',is_simulated:false,reviewed_at:null,reviewed_by:null,review_note:null as string|null,review_version:0,exam:{id:examId,title:exam.title},history:[] as object[]};
  const summary=()=>({total:1,new:event.status==='NEW'?1:0,reviewed:event.status==='REVIEWED'?1:0,confirmed:event.status==='CONFIRMED'?1:0,dismissed:event.status==='DISMISSED'?1:0,high_priority:0,total_students:2,taking:0,submitted:2});
  await page.route(`**/api/v1/exams/${examId}`,route=>route.fulfill({headers:cors,json:{data:exam}}));
  const first = { id: attemptId, student, attempt_number: 1, status: 'submitted', highest_severity: 'low', ...summary(), started_at: '2026-10-12T01:00:00Z', submitted_at: '2026-10-12T01:40:00Z' };
  const second = { ...first, id: '66666666-6666-4666-8666-666666666666', attempt_number: 2, total: 0, new: 0, highest_severity: null, started_at: '2026-10-13T01:00:00Z', submitted_at: '2026-10-13T01:40:00Z' };
  const attempts = [first, ...(multipleAttempts ? [second] : []), { id: '55555555-5555-4555-8555-555555555555', student: { id: 'student-2', full_name: 'Trần Gia Huy', student_code: '102220002' }, attempt_number: 1, status: 'submitted', total: 0, highest_severity: null, new: 0, reviewed: 0, confirmed: 0, dismissed: 0 }];
  await page.route(`**/api/v1/proctoring/exams/${examId}/report**`,route=>route.fulfill({headers:cors,json:{data:{exam_id:examId,exam_title:exam.title,exam,is_simulated:false,summary:summary(),types:[{event_type:'tab_switched',count:1}],students_requiring_review:[],participating_students:2,students_with_alerts:1,total_attempts:attempts.length,pagination:{page:1,limit:30,total:attempts.length},attempts}}}));
  await page.route('**/api/v1/proctoring/attempts/*/timeline**', route => {
    const selected = new URL(route.request().url()).pathname.includes(second.id) ? second : first;
    return route.fulfill({ headers: cors, json: { data: {
      attempt_id: selected.id, attempt_number: selected.attempt_number, exam_id: examId, student, status: 'submitted',
      started_at: selected.started_at, submitted_at: selected.submitted_at,
      attempts: multipleAttempts ? [second, first] : [first], recording_url: null,
      total_events: selected.total, truncated: false, summary: { ...summary(), total: selected.total, highest_severity: selected.highest_severity },
      entries: [{ id: 'started', kind: 'started', at: selected.started_at, label: 'Bắt đầu bài thi' },
        ...(selected.id === attemptId ? [{ id: eventId, kind: 'event', at: event.occurred_at, event }] : []),
        { id: 'submitted', kind: 'submitted', at: selected.submitted_at, label: 'Nộp bài' }],
    } } });
  });
  await page.route(`**/api/v1/proctoring/events/${eventId}**`,async route=>{
    if(route.request().method()==='OPTIONS')return route.fulfill({status:204,headers:cors});
    if(route.request().method()==='PATCH'){
      const update=route.request().postDataJSON();event.status=update.status;event.review_note=update.note;event.review_version++;
      if (update.correction) Object.assign(event, { metadata: { corrected_object: update.correction } });
      event.history.push({id:`review-${event.review_version}`,at:'2026-10-26T03:00:00Z',status:event.status,actor:'Giảng viên kiểm thử',note:event.review_note});
    }
    return route.fulfill({headers:cors,json:{data:event}});
  });
  return event;
}

for (const width of [1440, 390]) test(`private timeline preview, dismissal and resume at ${width}px`, async ({ page }, info) => {
  await page.setViewportSize({ width, height: 960 });
  const event = await setup(page);
  const lock = { status: 'terminated', threshold: 3, warning_count: 3, locked_by_policy: true,
    remaining_seconds_at_lock: 280, can_reopen: false, reason: 'REVIEW_WARNINGS' as string | null };
  const headers = { ...cors, 'access-control-allow-methods': 'GET,POST,PATCH,OPTIONS' };
  const sample = { id: 'a'.repeat(32), timestamp: event.occurred_at, width: 640, height: 480,
    bounding_boxes: [[.78, .25, 1, .77]], directions: [], expires_at: '2027-01-01T00:00:00Z' };
  Object.assign(event, { provider: 'local_yolo', source: 'OBJECT', event_type: 'object_phone',
    message: 'Phát hiện điện thoại', has_snapshot: true, evidence: { kind:'metadata', snapshots: [sample] }, attempt_lock: lock });
  await page.route('**/api/v1/proctoring/attempts/*/timeline**', route => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    lock.can_reopen = lock.locked_by_policy && event.status === 'DISMISSED';
    if (event.status === 'DISMISSED') { lock.warning_count = 1; lock.reason = null; }
    return route.fulfill({ headers, json: { data: { attempt_id: attemptId, exam_id: examId, student: event.student,
      status: lock.status, attempt_lock: lock, gaze_calibrated: false, total_events: 1, truncated: false,
      started_at: '2026-10-12T01:00:00Z', submitted_at: lock.locked_by_policy ? event.occurred_at : null,
      summary: { total: 1, new: event.status === 'NEW' ? 1 : 0, dismissed: event.status === 'DISMISSED' ? 1 : 0, confirmed: 0, highest_severity: event.severity },
      entries: [{ id: event.id, kind: 'event', at: event.occurred_at, event }] } } });
  });
  await page.route(`**/api/v1/proctoring/events/${eventId}/evidence**`, route => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    expect(new URL(route.request().url()).searchParams.get('sample_id')).toBe(sample.id);
    return route.fulfill({ headers, contentType: 'image/png', body: readFileSync('tests/fixtures/proctor-evidence.png') });
  });
  let reopens = 0;
  await page.route(`**/api/v1/proctoring/sessions/${attemptId}/reopen`, route => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    expect(route.request().method()).toBe('POST');
    reopens++;
    lock.locked_by_policy = false; lock.status = 'in_progress';
    return route.fulfill({ headers, json: { data: { status: lock.status } } });
  });
  await page.goto(`/dashboard/monitor/${examId}/${attemptId}`, { waitUntil: 'domcontentloaded' });
  const timeline = page.getByRole('dialog', { name:'Dòng thời gian sinh viên' });
  const resume = timeline.getByRole('button', { name: 'Mở lại bài thi' });
  await expect(resume).toBeDisabled();
  await expect(timeline).toContainText('Chưa có mốc nhìn thẳng');
  await expect(timeline).toContainText('Khung nhận diện chạm mép ảnh');
  const preview = timeline.getByRole('button', { name: /Xem ảnh và xét duyệt/ });
  await preview.scrollIntoViewIfNeeded();
  await expect.poll(() => preview.locator('img').evaluateAll(images => (images[0] as HTMLImageElement | undefined)?.naturalWidth)).toBe(640);
  await expect(preview.locator('rect')).toHaveCount(1);
  expect(event.status).toBe('NEW');
  expect(await timeline.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await page.screenshot({ path: info.outputPath('timeline.png') });
  const scrollTop = () => timeline.locator('.modal-body').evaluate(el => el.scrollTop);
  const beforePreview = await scrollTop();
  await preview.click();
  const detail = page.getByRole('dialog', { name: 'Chi tiết cảnh báo' });
  const back = detail.getByRole('button', { name: 'Quay lại dòng thời gian' });
  await expect(timeline).toBeHidden();
  await expect(detail.getByRole('img', {name: /Ảnh bằng chứng/})).toBeVisible();
  await detail.locator('.modal-body').evaluate(el => { el.scrollTop = el.scrollHeight; });
  await expect(back).toBeInViewport();
  await page.screenshot({ path: info.outputPath('detail-back.png') });
  await back.click();
  await expect(detail).toBeHidden();
  await expect(preview).toBeFocused();
  await expect.poll(scrollTop).toBe(beforePreview);
  await preview.click();
  await detail.getByLabel('Vật thể thực tế trong vùng AI đánh dấu').selectOption('background_screen');
  await detail.getByRole('button', { name:'Báo sai và hủy lỗi', exact:true }).click();
  await expect(detail.getByRole('status')).toContainText('Máy tính hoặc màn hình phía sau');
  await expect.poll(() => event.status).toBe('DISMISSED');
  await page.keyboard.press('Escape');
  await expect(resume).toBeEnabled();
  await expect(timeline.getByRole('button', { name: /Xem lại ảnh/ })).toBeVisible();
  await expect(timeline.locator('li[data-status=DISMISSED]')).toContainText('Đã bỏ qua');
  await resume.click();
  await expect(timeline).toContainText('Đang làm bài');
  await expect(resume).toHaveCount(0);
  expect(reopens).toBe(1);
});

test('return to a later timeline page after automatic review', async ({ page }) => {
  const event = await setup(page);
  await page.setViewportSize({width: 1280, height: 720});
  await page.route('**/api/v1/proctoring/attempts/*/timeline**', route => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({status: 204, headers: cors});
    const first = new URL(route.request().url()).searchParams.get('page') !== '2';
    const entries = first ? Array.from({length: 100}, (_, i) => ({
      id: 'row-' + i, kind: 'event', at: '2026-10-12T01:12:00Z', event: {...event, id: 'row-' + i, status: 'REVIEWED'},
    })) : [{id: event.id, kind: 'event', at: event.occurred_at, event}];
    return route.fulfill({headers: cors, json: {data: {
      attempt_id: attemptId, exam_id: examId, student: event.student, status: 'submitted',
      total_events: 101, truncated: first, entries,
    }}});
  });
  await page.goto(`/dashboard/monitor/${examId}/${attemptId}`, {waitUntil:'domcontentloaded'});
  const timeline = page.getByRole('dialog', {name:'Dòng thời gian sinh viên'});
  await timeline.getByRole('button', {name:'Xem thêm sự kiện'}).click();
  const links = timeline.getByRole('button', {name:'Chuyển thẻ trình duyệt', exact:true});
  await expect(links).toHaveCount(101);
  await links.last().scrollIntoViewIfNeeded();
  const scrollTop = () => timeline.locator('.modal-body').evaluate(el => el.scrollTop);
  const position = await scrollTop();
  expect(position).toBeGreaterThan(0);
  await links.last().click();
  await expect.poll(() => event.status).toBe('REVIEWED');
  await page.getByRole('button', {name:'Quay lại dòng thời gian'}).click();
  await expect(links).toHaveCount(101);
  await expect(links.last()).toBeFocused();
  await expect.poll(scrollTop).toBe(position);
});

for(const width of [390,768,1440])for(const theme of ['light','dark'] as const)test(`exam-specific monitoring report ${width}px ${theme}`,async({page},info)=>{
  await page.setViewportSize({width,height:960});await page.emulateMedia({colorScheme:theme,reducedMotion:'reduce'});await setup(page);
  await page.goto(`/dashboard/monitor/${examId}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading',{name:'Báo cáo giám sát',exact:true})).toBeVisible({ timeout: 45000 });
  await expect(page.getByText('Trần Gia Huy',{exact:true})).toBeVisible();
  const active=page.locator('.sidebar a[aria-current="page"]');await expect(active).toHaveAttribute('href','/dashboard/monitor');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  const detailLink=page.getByRole('link',{name:'Xem chi tiết Nguyễn Minh Anh, lần 1'});
  expect((await detailLink.boundingBox())!.height).toBeLessThanOrEqual(56);
  await page.screenshot({path:info.outputPath(`monitor-report-${theme}-${width}.png`),fullPage:true});
  await detailLink.click();
  await expect(page).toHaveURL(new RegExp(`/dashboard/monitor/${examId}/${attemptId}$`), { timeout: 30000 });
  const timeline=page.getByRole('dialog',{name:'Dòng thời gian sinh viên'});await expect(timeline).toContainText('102220001');
  await timeline.getByRole('button',{name:'Chuyển thẻ trình duyệt',exact:true}).click();
  const detail=page.getByRole('dialog',{name:'Chi tiết cảnh báo'});await expect(detail).toContainText('Đây là nhật ký thao tác trình duyệt, không có ảnh camera đi kèm.');
  if(width===390){const bounds=await detail.boundingBox();expect(bounds?.width).toBe(390);expect(bounds?.height).toBe(960);}
  await expect(detail.locator('img')).toHaveCount(0);
  await detail.getByRole('button',{name:'Xác nhận',exact:true}).click();await expect(detail.getByRole('button',{name:'Xác nhận',exact:true})).toBeDisabled();
  await detail.getByRole('button',{name:'Bỏ qua',exact:true}).click();await expect(detail.getByRole('button',{name:'Bỏ qua',exact:true})).toBeDisabled();
  await detail.locator('.modal-body').evaluate(body=>{body.scrollTop=0;});
  await page.screenshot({path:info.outputPath(`monitor-evidence-${theme}-${width}.png`)});
  await page.reload();await expect(timeline).toContainText('Đã bỏ qua');
  await timeline.getByRole('link',{name:'Báo cáo giám sát',exact:false}).click();
  await expect(page).toHaveURL(new RegExp(`/dashboard/monitor/${examId}$`));
  await page.getByRole('link',{name:'Quay lại Giám sát'}).click();await expect(page).toHaveURL(/\/dashboard\/monitor$/);
});

for (const width of [1440, 320]) test(`monitoring student name switches between distinct attempts at ${width}px`, async ({ page }, info) => {
  await page.setViewportSize({ width, height: 960 });
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
  await setup(page, true);
  const secondId = '66666666-6666-4666-8666-666666666666';
  const scope = '?student_id=student-1';
  await page.goto(`/dashboard/monitor/${examId}${scope}`, { waitUntil: 'domcontentloaded' });
  const name = page.getByRole('link', { name: 'Xem các lần làm của Nguyễn Minh Anh, lần 2', exact: true });
  await expect(name).toBeVisible({ timeout: 45000 });
  await name.click();
  const timeline = page.getByRole('dialog', { name: 'Dòng thời gian sinh viên' });
  await expect(timeline).toContainText('Lần làm thứ 2');
  await expect(timeline).toContainText('Không có cảnh báo giám sát trong lượt thi này.');
  const picker = timeline.getByRole('combobox', { name: 'Chọn lần làm của Nguyễn Minh Anh' });
  await expect(picker).toHaveValue(secondId);
  await picker.selectOption(attemptId);
  await expect(page).toHaveURL(new RegExp(`/dashboard/monitor/${examId}/${attemptId}\\?student_id=student-1$`));
  await expect(timeline).toContainText('Lần làm thứ 1');
  await expect(timeline.getByRole('button', { name: 'Chuyển thẻ trình duyệt', exact: true })).toBeVisible();
  await expect(picker).toHaveValue(attemptId);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  await page.screenshot({ path: info.outputPath(`monitor-attempt-picker-${width}.png`) });
  await picker.selectOption(secondId);
  await expect(timeline).toContainText('Lần làm thứ 2');
  await expect(timeline.getByRole('button', { name: 'Chuyển thẻ trình duyệt', exact: true })).toHaveCount(0);
});

test('review status buttons filter the student timeline without opening each event', async ({page}) => {
  const event = await setup(page);
  const states = ['NEW', 'REVIEWED', 'CONFIRMED', 'DISMISSED'];
  await page.route('**/api/v1/proctoring/attempts/*/timeline**', route => {
    const filter = new URL(route.request().url()).searchParams.get('review_status');
    const entries = states.filter(status => !filter || status === filter).map(status => ({
      id: status, kind: 'event', at: event.occurred_at, event: {...event, id: status, status},
    }));
    return route.fulfill({headers: cors, json: {data: {attempt_id: attemptId, exam_id: examId, student: event.student,
      status:'submitted', total_events:4, truncated:false, entries,
      summary:{total:4,new:1,reviewed:1,confirmed:1,dismissed:1,highest_severity:'low'},
    }}});
  });
  await page.goto('/dashboard/monitor/'+examId+'/'+attemptId);
  const dialog = page.getByRole('dialog', {name:'Dòng thời gian sinh viên'});
  const rows = dialog.locator('li[data-status]');
  await expect(rows).toHaveCount(4);
  expect(new Set(await rows.evaluateAll(items=>items.map(item=>getComputedStyle(item).borderLeftColor))).size).toBe(4);
  for (const [i,label] of ['Chưa xem','Đã xem','Đã xác nhận','Đã bỏ qua'].entries()) {
    const filter = dialog.getByRole('button',{name:label+' 1',exact:true});
    await filter.click();
    await expect(filter).toHaveAttribute('aria-pressed','true');
    await expect(rows).toHaveCount(1);
    await expect(rows).toHaveAttribute('data-status', states[i]);
    await expect(rows).toContainText(label);
  }
  await dialog.getByRole('button',{name:'Tất cả 4'}).click();
  await expect(rows).toHaveCount(4);
});

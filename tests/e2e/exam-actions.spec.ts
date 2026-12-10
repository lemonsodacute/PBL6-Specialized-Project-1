import { expect, test, type Page } from '@playwright/test';
import { uiSession } from './ui-fixtures';

const draftId = '22222222-2222-4222-8222-222222222222';
const publishedId = '33333333-3333-4333-8333-333333333333';
const resultsId = '44444444-4444-4444-8444-444444444444';
const closedId = '55555555-5555-4555-8555-555555555555';
const base = { created_by: '11111111-1111-4111-8111-111111111111', attempt_count:0,completed_attempt_count:0,description: null, duration_minutes: 30, questions_count: 5, classes: [], require_camera: true, require_mic: true,
  start_time: '2099-01-01T01:00:00Z', end_time: '2099-01-01T02:00:00Z' };
async function setup(page: Page, role: 'teacher' | 'admin' = 'teacher') {
  const session = await uiSession(page, role);
  session.exams = [{ ...base, id: draftId, title: 'Đề nháp', status: 'draft' }, { ...base, id: publishedId, title: 'Đề xuất bản', status: 'published' },
    { ...base, id: resultsId, attempt_count:1,completed_attempt_count:1, title: 'Đề đã có bài nộp', status: 'published',
      start_time: '2026-10-01T01:00:00Z', end_time: '2026-10-01T02:00:00Z',
      ...(role === 'admin' ? { deletion_request: { status: 'PENDING', reason: 'Giảng viên đề nghị xóa đề đã kết thúc' } } : {}) }, { ...base, id: closedId, title: 'Đề đóng', status: 'closed' }];
  await page.context().addCookies([{ name: 'auth_token', value: `fixture.${Buffer.from(JSON.stringify({role})).toString('base64url')}.signature`, url: 'http://localhost:3000' }]);
  const state = { session, reportsStatus: 200, actionStatus: 200, actionCode: '', gate: null as Promise<void> | null, mutations: [] as { method: string; id: string; body: unknown }[] };
  const headers = { 'access-control-allow-origin': process.env.PLAYWRIGHT_BASE_URL ?? 'http://localhost:3000', 'access-control-allow-credentials': 'true', 'access-control-allow-headers': 'authorization,content-type', 'access-control-allow-methods': 'GET,POST,PATCH,DELETE,OPTIONS' };
  await page.route('**/api/v1/teacher/reports', async route => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    await route.fulfill({ status: state.reportsStatus, headers, json: state.reportsStatus === 200 ? { data: { exams: session.exams, completed_statuses: ['submitted','auto_submitted','terminated'],
      results: [{ exam_id: resultsId, status: 'submitted' }] } } : { error: { code: 'TEST_ERROR', message: 'PRIVATE_DATABASE_ERROR' } } });
  });
  await page.route('**/api/v1/exams?**',route=>route.fulfill({headers,json:{data:session.exams.map(exam=>state.reportsStatus===200?exam:{...exam,attempt_count:undefined,completed_attempt_count:undefined})}}));
  await page.route('**/api/v1/exams/**', async route => {
    const request = route.request();
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    if (!['POST', 'PATCH', 'DELETE'].includes(request.method())) return route.fallback();
    const path = new URL(request.url()).pathname.split('/');
    const id = path[4]; // /api/v1/exams/<exam-id>/...
    const body = request.method() === 'POST' || request.method() === 'PATCH' ? request.postDataJSON() : null;
    state.mutations.push({ method: request.method(), id, body });
    if (state.gate) await state.gate;
    if (state.actionStatus !== 200) return route.fulfill({ status: state.actionStatus, headers, json: { error: { code: state.actionCode, message: 'PRIVATE_DATABASE_ERROR' } } });
    if (path.includes('deletion-request')) {
      const exam = session.exams.find(exam => exam.id === id);
      if (exam) {
        if (request.method() === 'DELETE') exam.deletion_request = { status: 'CANCELLED' };
        else if (path.includes('review')) {
          const approval = (body as { approve: boolean }).approve;
          exam.deletion_request = { status: approval ? 'EXECUTED' : 'REJECTED' };
          if (approval) session.exams = session.exams.filter(item => item.id !== id);
        } else exam.deletion_request = { status: 'PENDING', reason: (body as { reason: string }).reason };
      }
    } else if (request.method() === 'DELETE') session.exams = session.exams.filter(exam => exam.id !== id);
    else session.exams.forEach(exam => { if (exam.id === id) Object.assign(exam, body); });
    await route.fulfill({ headers, json: { data: { deleted: request.method() === 'DELETE' } } });
  });
  await page.goto('/dashboard/exams');
  await expect(page.getByRole(role === 'admin' ? 'row' : 'article').filter({ hasText: 'Đề nháp' })).toBeVisible({timeout:45_000});
  return state;
}

test('desktop exam card has preview, primary and menu with state restrictions', async ({ page }) => {
  await setup(page);
  const draft = page.getByRole('article').filter({ hasText: 'Đề nháp' });
  await expect(draft.getByRole('button', { name: 'Xem / Sửa', exact: true })).toBeVisible();
  await expect(draft.getByRole('button')).toHaveCount(2);
  await expect(draft.getByRole('link', { name: 'Xem toàn bộ đề thi Đề nháp' })).toHaveAttribute('href', `/dashboard/exams/${draftId}/preview`);
  const submitted = page.getByRole('article').filter({ hasText: 'Đề đã có bài nộp' });
  await expect(submitted.getByRole('link', { name: 'Xem kết quả' })).toHaveAttribute('href', `/dashboard/exams/${resultsId}/attempts`);
  await draft.getByRole('button', { name: 'Thao tác đề Đề nháp' }).click();
  await expect(page.getByRole('menuitem')).toHaveText(['Xem toàn bộ đề thi', 'Xem / Sửa', 'Xuất bản', 'Xóa đề']);
  await page.keyboard.press('Escape');
  await submitted.getByRole('button', { name: 'Thao tác đề Đề đã có bài nộp' }).click();
  await expect(page.getByRole('menuitem', { name: 'Đóng đề', exact: true })).toBeDisabled();
  await expect(page.getByRole('menuitem', { name: 'Yêu cầu Admin xóa đề', exact: true })).toBeEnabled();
  await expect(page.getByText(/chỉ Admin mới có thể xóa sau khi giảng viên yêu cầu/)).toBeVisible();
  await expect(page.getByRole('menuitem', { name: 'Xem giám sát' })).toHaveAttribute('href', `/dashboard/monitor/${resultsId}`);
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Thao tác đề Đề đóng' }).click();
  await expect(page.getByRole('menuitem', { name: 'Xem chi tiết', exact: true })).toBeVisible();
  await expect(page.getByRole('menuitem', { name: 'Đóng đề', exact: true })).toHaveCount(0);
  await expect(page.getByRole('menuitem', { name: 'Xuất bản', exact: true })).toHaveCount(0);
});

test('publish uses existing PATCH and close/delete require modal confirmation', async ({ page }) => {
  const state = await setup(page);
  await page.getByRole('button', { name: 'Thao tác đề Đề nháp' }).click();
  await page.getByRole('menuitem', { name: 'Xuất bản', exact: true }).click();
  await expect(page.getByRole('article').filter({ hasText: 'Đề nháp' })).toContainText('Đã xuất bản');
  expect(state.mutations).toEqual([{ method: 'PATCH', id: draftId, body: { status: 'published' } }]);
  await page.getByRole('button', { name: 'Thao tác đề Đề xuất bản' }).click();
  await page.getByRole('menuitem', { name: 'Đóng đề', exact: true }).click();
  const close = page.getByRole('dialog', { name: 'Đóng đề thi?' });
  await expect(close).toContainText('Sinh viên sẽ không thể tiếp tục làm bài');
  expect(state.mutations).toHaveLength(1);
  await close.getByRole('button', { name: 'Hủy', exact: true }).click();
  await expect(close).toHaveCount(0); expect(state.mutations).toHaveLength(1);
  await page.getByRole('button', { name: 'Thao tác đề Đề xuất bản' }).click();
  await page.getByRole('menuitem', { name: 'Đóng đề', exact: true }).click();
  await close.getByRole('button', { name: 'Đóng đề', exact: true }).click();
  await expect(page.getByRole('article').filter({ hasText: 'Đề xuất bản' })).toContainText('Đã đóng');
  expect(state.mutations[1]).toEqual({ method: 'PATCH', id: publishedId, body: { status: 'closed' } });
  await page.getByRole('button', { name: 'Thao tác đề Đề đóng' }).click();
  await page.getByRole('menuitem', { name: 'Xóa đề', exact: true }).click();
  const remove = page.getByRole('dialog', { name: 'Xóa đề thi?' });
  await expect(remove).toContainText('Đề chưa có bài làm sẽ được ẩn khỏi danh sách.');
  expect(state.mutations).toHaveLength(2);
  await remove.getByRole('button', { name: 'Xóa', exact: true }).click();
  await expect(page.getByRole('article').filter({ hasText: 'Đề đóng' })).toHaveCount(0);
  expect(state.mutations[2]).toEqual({ method: 'DELETE', id: closedId, body: null });
});

test('menu supports arrow keys, escape, outside click and focus return', async ({ page }) => {
  await setup(page);
  const trigger = page.getByRole('button', { name: 'Thao tác đề Đề nháp' });
  await trigger.focus(); await page.keyboard.press('ArrowDown');
  await expect(page.getByRole('menuitem', { name: 'Xem toàn bộ đề thi', exact: true })).toBeFocused();
  await page.keyboard.press('ArrowDown'); await expect(page.getByRole('menuitem', { name: 'Xem / Sửa', exact: true })).toBeFocused();
  await page.keyboard.press('ArrowDown'); await expect(page.getByRole('menuitem', { name: 'Xuất bản', exact: true })).toBeFocused();
  await page.keyboard.press('End'); await expect(page.getByRole('menuitem', { name: 'Xóa đề', exact: true })).toBeFocused();
  await page.keyboard.press('Escape'); await expect(page.getByRole('menu')).toHaveCount(0); await expect(trigger).toBeFocused();
  await trigger.click(); await page.getByRole('main').click({position:{x:4,y:4}});
  await expect(page.getByRole('menu')).toHaveCount(0);
});

test('running camera exam without submitted work uses monitoring primary from actual time', async ({ page }) => {
  const state = await setup(page);
  Object.assign(state.session.exams.find(exam => exam.id === publishedId)!, {
    start_time: new Date(Date.now() - 60_000).toISOString(), end_time: new Date(Date.now() + 3_600_000).toISOString(),
  });
  await page.getByRole('button', { name: 'Tải lại danh sách' }).click();
  const row = page.getByRole('article').filter({ hasText: 'Đề xuất bản' });
  await expect(row.getByRole('link', { name: 'Giám sát', exact: true })).toHaveAttribute('href', `/dashboard/monitor/${publishedId}`);
  await expect(row.getByRole('button', { name: 'Xem / Sửa', exact: true })).toHaveCount(0);
});

test('stale attempt race is rejected by backend and errors keep confirmation open', async ({ page }) => {
  const state = await setup(page); state.actionStatus = 409; state.actionCode = 'EXAM_HAS_ATTEMPTS';
  await page.getByRole('button', { name: 'Thao tác đề Đề nháp' }).click(); await page.getByRole('menuitem', { name: 'Xóa đề' }).click();
  const dialog = page.getByRole('dialog', { name: 'Xóa đề thi?' });
  let release!: () => void; state.gate = new Promise<void>(resolve => { release = resolve; });
  await dialog.getByRole('button', { name: 'Xóa', exact: true }).click();
  await expect(dialog.getByRole('button', { name: 'Hủy', exact: true })).toBeDisabled();
  await page.keyboard.press('Escape'); await expect(dialog).toBeVisible(); release();
  await expect(dialog.getByRole('alert')).toContainText('Đề đã có bài làm.');
  await expect(page.getByText('PRIVATE_DATABASE_ERROR')).toHaveCount(0);
  await expect(page.getByRole('article').filter({ hasText: 'Đề nháp' })).toBeVisible();
  expect(state.mutations).toHaveLength(1);
});

test('unknown attempt state never enables destructive actions and retry recovers', async ({ page }) => {
  const state = await setup(page); state.reportsStatus = 500;
  await page.getByRole('button', { name: 'Tải lại danh sách' }).click();
  await page.getByRole('button', { name: 'Thao tác đề Đề nháp' }).click();
  await expect(page.getByRole('menuitem', { name: 'Xóa đề' })).toBeDisabled();
  await expect(page.getByText(/Chưa kiểm tra được tình trạng bài làm/)).toBeVisible();
  await page.keyboard.press('Escape'); state.reportsStatus = 200;
  await page.getByRole('button', { name: 'Tải lại danh sách' }).click();
  await page.getByRole('button', { name: 'Thao tác đề Đề nháp' }).click();
  await expect(page.getByRole('menuitem', { name: 'Xóa đề' })).toBeEnabled();
});

for (const width of [375, 768, 1440]) test(`menu stays in viewport and escapes card clipping at ${width}px`, async ({ page }) => {
  await page.setViewportSize({ width, height: 720 }); await setup(page);
  const row = page.getByRole('article').filter({ hasText: 'Đề đã có bài nộp' });
  const trigger = row.getByRole('button', { name: 'Thao tác đề Đề đã có bài nộp' });
  await trigger.scrollIntoViewIfNeeded();
  await expect(row.getByRole('link', { name: 'Xem kết quả' })).toBeVisible();
  await expect(row.getByRole('link', { name: 'Xem toàn bộ đề thi Đề đã có bài nộp' })).toBeVisible();
  const overflow = await row.locator('.ui-button').evaluateAll(nodes => nodes.filter(node => node.scrollWidth > node.clientWidth + 1).map(node => node.textContent));
  expect(overflow).toEqual([]);
  await trigger.click(); const menu = page.getByRole('menu'); await expect(menu).toBeVisible();
  const bounds = await menu.boundingBox(); expect(bounds!.x).toBeGreaterThanOrEqual(0); expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(width);
  expect(bounds!.y).toBeGreaterThanOrEqual(0); expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(720);
  expect(await menu.evaluate(node => node.parentElement === document.body)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('teacher must provide a reason before requesting deletion, then can withdraw consent', async ({ page }) => {
  const state = await setup(page);
  const row = page.getByRole('article').filter({ hasText: 'Đề đã có bài nộp' });
  await row.getByRole('button', { name: 'Thao tác đề Đề đã có bài nộp' }).click();
  await page.getByRole('menuitem', { name: 'Yêu cầu Admin xóa đề' }).click();
  const dialog = page.getByRole('dialog', { name: 'Yêu cầu Admin xóa đề?' });
  await expect(dialog).toContainText('Bài đã nộp, điểm và lịch sử giám sát vẫn được giữ');
  await dialog.getByRole('button', { name: 'Gửi yêu cầu' }).click();
  await expect(dialog.getByRole('alert')).toBeVisible();
  await dialog.getByRole('textbox', { name: 'Lý do đề nghị xóa' }).fill('Đề thi đã tổ chức xong và cần lưu trữ');
  await dialog.getByRole('button', { name: 'Gửi yêu cầu' }).click();
  await expect(dialog).toHaveCount(0);
  expect(state.mutations.at(-1)).toEqual({ method: 'POST', id: resultsId,
    body: { reason: 'Đề thi đã tổ chức xong và cần lưu trữ' } });
  await row.getByRole('button', { name: 'Thao tác đề Đề đã có bài nộp' }).click();
  await page.getByRole('menuitem', { name: 'Hủy yêu cầu xóa' }).click();
  await page.getByRole('dialog', { name: 'Hủy yêu cầu xóa?' }).getByRole('button', { name: 'Hủy yêu cầu' }).click();
  expect(state.mutations.at(-1)).toEqual({ method: 'DELETE', id: resultsId, body: null });
});

test('Admin can approve only a Teacher pending request and the exam disappears without deleting attempt records', async ({ page }) => {
  const state = await setup(page, 'admin');
  const row = page.getByRole('row').filter({ hasText: 'Đề đã có bài nộp' });
  await row.getByRole('button', { name: 'Thao tác đề Đề đã có bài nộp' }).click();
  await expect(page.getByRole('menuitem', { name: 'Phê duyệt yêu cầu xóa' })).toBeEnabled();
  await page.getByRole('menuitem', { name: 'Phê duyệt yêu cầu xóa' }).click();
  const dialog = page.getByRole('dialog', { name: 'Phê duyệt xóa đề đã có bài làm?' });
  await expect(dialog).toContainText('Giảng viên đề nghị xóa đề đã kết thúc');
  await dialog.getByRole('button', { name: 'Phê duyệt xóa' }).click();
  await expect(row).toHaveCount(0);
  expect(state.mutations.at(-1)).toEqual({ method: 'POST', id: resultsId, body: { approve: true, note: '' } });
});


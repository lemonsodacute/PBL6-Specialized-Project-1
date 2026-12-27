import { expect, test, type Page } from '@playwright/test';
import { uiSession, fixtureUser } from './ui-fixtures';
import type { AttemptLike } from '@/lib/studentExamStatus';

test.use({ locale: 'vi-VN', timezoneId: 'Asia/Ho_Chi_Minh' });
async function setup(page: Page) {
  const session = await uiSession(page, 'student');
  await page.context().addCookies([{ name: 'auth_token', value: `fixture.${Buffer.from(JSON.stringify({ role: 'student' })).toString('base64url')}.fixture`, url: process.env.PLAYWRIGHT_BASE_URL ?? 'http://localhost:3000' }]);
  await page.routeWebSocket('**/api/v1/**', () => {});
  const now = Date.now();
  const common = { status: 'published', start_time: new Date(now - 3600000).toISOString(), end_time: new Date(now + 86400000).toISOString(),
    duration_minutes: 60, questions_count: 10, require_camera: true, require_mic: true, max_attempts: 1, attempt: null as AttemptLike | null,
    classes: [{ id: 'class-1', name: 'Lớp kiểm chứng giao diện' }] };
  const rows = [
    { ...common, id: 'working', title: 'Bài kiểm tra đang làm', attempt: { id: 'attempt-working', status: 'in_progress', exam_id: 'working', student_id: fixtureUser.id, server_deadline_at: common.end_time } },
    { ...common, id: 'open', title: 'Quá trình quản trị mạng' },
    { ...common, id: 'future-1', title: 'Đánh giá cuối chương Lập trình Web — tiêu đề dài để kiểm tra hiển thị', start_time: new Date(now + 3600000).toISOString() },
    { ...common, id: 'future-2', title: 'Đánh giá cuối chương Cơ sở dữ liệu', start_time: new Date(now + 7200000).toISOString(), require_camera: false, require_mic: false },
    { ...common, id: 'done', title: 'Bài kiểm tra đã nộp', attempt: { id: 'done-attempt', status: 'submitted', exam_id: 'done', student_id: fixtureUser.id } },
    { ...common, id: 'graded', title: 'Thực hành Quản trị mạng', end_time: new Date(now - 1800000).toISOString(), max_attempts: 10,
      classes: ['Quản trị mạng', 'Lập trình Web - Nhóm 1', 'Lập trình Web - Nhóm 2', 'Công nghệ phần mềm - Nhóm 1 · HK1 2026/2027'].map((name, index) => ({ id: `class-${index + 1}`, name })),
      attempt: { id: 'graded-attempt', status: 'submitted', exam_id: 'graded', student_id: fixtureUser.id, score: 0, max_score: 20, submitted_at: new Date(now - 2700000).toISOString() } },
  ];
  session.exams = rows;
  return { session, rows };
}
const paint = (el: Element) => {
  const s = getComputedStyle(el);
  return { color: s.backgroundColor, image: s.backgroundImage, size: s.backgroundSize, repeat: s.backgroundRepeat, position: s.backgroundPosition };
};
const card = (page: Page, title: string) => page.locator('.student-exam-card').filter({ has: page.getByRole('heading', { name: title, exact: true }) });

for (const theme of ['light', 'dark'] as const) for (const width of [1440, 1024, 768, 390]) {
  test(`exam cards and exact Login canvas fit ${width}px ${theme}`, async ({ page }, info) => {
    test.setTimeout(90000);
    await page.setViewportSize({ width, height: 1100 });
    await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
    const { rows } = await setup(page);
    await page.goto('/login', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { name: 'Đăng nhập', exact: true })).toBeVisible({ timeout: 30000 });
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    const loginCanvas = await page.locator('main').evaluate(paint);
    expect(loginCanvas.image).toContain('radial-gradient');
    expect(loginCanvas.size).toBe('26px 26px');
    if (width === 1440) await page.screenshot({ path: info.outputPath(`login-${theme}.png`) });
    await page.goto('/student/exams', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { name: 'Làm kiểm tra', level: 1, exact: true })).toBeVisible({ timeout: 30000 });
    await expect(page.locator('.student-exam-card')).toHaveCount(rows.length);
    expect(await page.locator('.app-shell').evaluate(paint)).toEqual(loginCanvas);
    await expect(page.locator('.workspace')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
    await expect(page.locator('.workspace')).toHaveCSS('background-image', 'none');
    await expect(page.locator('.student-exams-page')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
    await expect(page.locator('.sidebar')).toHaveCSS('background-image', 'none');
    await expect(page.locator('.student-exam-section h2')).toHaveText(['Đang làm', 'Đang diễn ra', 'Sắp diễn ra', 'Đã làm']);
    const completedCard = card(page, rows[4].title);
    await expect(page.locator('[data-exam-group="completed"]').getByRole('heading', { name: rows[4].title, exact: true })).toBeVisible();
    await expect(completedCard.getByText('Đã nộp', { exact: true })).toBeVisible();
    await expect(completedCard.getByText('Đang chờ chấm', { exact: true })).toBeVisible();
    await expect(completedCard.getByRole('link', { name: 'Xem bài đã nộp', exact: true })).toHaveAttribute('href', '/student/attempts/done-attempt/result');
    await expect(completedCard.getByRole('button', { name: 'Làm lại bài thi' })).toHaveCount(0);
    const gradedCard = card(page, rows[5].title);
    await expect(gradedCard.getByText('0 / 20', { exact: true })).toBeVisible();
    const gradedLink = gradedCard.getByRole('link', { name: 'Xem kết quả', exact: true });
    await expect(gradedLink).toHaveAttribute('href', '/student/attempts/graded-attempt/result');
    expect((await completedCard.boundingBox())!.height).toBeLessThanOrEqual(width >= 768 ? 140 : 220);
    if (width >= 768) expect((await gradedLink.boundingBox())!.width).toBeLessThan(200);
    const details = completedCard.locator('details');
    const disclosure = details.locator('summary');
    const deadline = details.getByText('Hạn làm bài', { exact: true });
    await expect(deadline).toBeHidden();
    await disclosure.press('Enter');
    await expect(deadline).toBeVisible();
    await expect(details.getByText('Camera', { exact: true })).toBeVisible();
    await expect(details.getByText('Đã dùng 1/1 lượt.', { exact: false })).toBeVisible();
    for (const row of rows) {
      const item = card(page, row.title);
      const shadow = await item.evaluate(el => getComputedStyle(el).boxShadow);
      if (row.id === 'working') {
        await expect(item).toHaveCSS('border-top-width', '1px');
        await expect(item).toHaveCSS('border-left-width', '1px');
        expect(shadow).toBe('none');
      } else if (row.attempt?.status === 'submitted') {
        await expect(item).toHaveCSS('border-top-width', '1px');
        expect(shadow).toBe('none');
      } else {
        await expect(item).toHaveCSS('border-top-width', '1px');
        await expect(item).toHaveCSS('border-left-width', '4px');
        expect(shadow).not.toContain('5px 5px 0px');
      }
      await expect(item.locator('time').first()).toHaveAttribute('datetime', row.start_time);
      await expect(item.locator('time').last()).toHaveAttribute('datetime', row.end_time);
      await expect(item).toContainText('60 phút');
      await expect(item).toContainText('10 câu');
      expect((await item.locator('.student-exam-actions .ui-button').boundingBox())!.height).toBeGreaterThanOrEqual(44);
      expect(await item.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      await expect(item.getByText('Camera', { exact: true })).toHaveCount(row.require_camera ? 1 : 0);
      await expect(item.getByText('Microphone', { exact: true })).toHaveCount(row.require_mic ? 1 : 0);
      if (theme === 'light') await expect(item).toHaveCSS('background-color', 'rgb(255, 255, 255)');
    }
    await disclosure.press('Enter');
    await expect(deadline).toBeHidden();
    await disclosure.blur();
    await expect(card(page, rows[0].title).getByRole('link', { name: 'Tiếp tục làm bài' })).toBeEnabled();
    const action = card(page, rows[1].title).getByRole('link', { name: 'Bắt đầu làm bài' });
    await expect(action).toBeEnabled();
    await expect(card(page, rows[2].title).getByRole('button', { name: 'Chưa đến giờ bắt đầu' })).toBeDisabled();
    const list = page.locator('[data-exam-group="upcoming"] .student-exam-grid');
    const listBox = (await list.boundingBox())!;
    const upcoming = card(page, rows[3].title);
    const upcomingBox = (await upcoming.boundingBox())!;
    expect(upcomingBox.width).toBeCloseTo(listBox.width, 0);
    const [opens, closes] = await upcoming.locator('dt').all();
    const openBox = (await opens.boundingBox())!;
    const closeBox = (await closes.boundingBox())!;
    expect(closeBox.y).toBeCloseTo(openBox.y, 0);
    expect(closeBox.x).toBeGreaterThan(openBox.x);
    if (listBox.width > 920) {
      const button = (await upcoming.getByRole('button').boundingBox())!;
      expect(button.x).toBeGreaterThan(closeBox.x);
      expect(upcomingBox.height).toBeLessThan(165);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await action.focus(); await expect(action).toHaveCSS('outline-style', 'solid'); await action.blur();
    await page.evaluate(() => { window.scrollTo(0, 0); return document.fonts.ready; });
    await page.screenshot({ path: info.outputPath(`student-exams-${width}-${theme}.png`), animations: 'disabled' });
    if (width === 1440 || width === 390) {
      await page.locator('[data-exam-group="upcoming"]').scrollIntoViewIfNeeded();
      await page.screenshot({ path: info.outputPath(`upcoming-${width}-${theme}.png`), animations: 'disabled' });
      if (width === 390) {
        await page.setViewportSize({ width: 320, height: 1100 });
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
        expect((await gradedLink.boundingBox())!.height).toBeGreaterThanOrEqual(44);
        expect(await gradedCard.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      }
      const completedSection = page.locator('[data-exam-group="completed"]');
      await completedSection.evaluate(section => section.scrollIntoView({ block: 'start' }));
      await completedSection.screenshot({ path: info.outputPath(`completed-${width === 390 ? 320 : width}-${theme}.png`), animations: 'disabled' });
    }
  });
}

test('filter, completion refresh and empty state retain exam behavior', async ({ page }) => {
  const { session, rows } = await setup(page);
  const cards = page.locator('.student-exam-card');
  const completed = page.locator('[data-exam-group="completed"]');
  const notice = page.getByText('Hiện bạn chưa có bài kiểm tra nào cần làm.', { exact: true });
  await page.goto('/student/exams?period=upcoming');
  await expect(cards).toHaveCount(2);
  const filter = page.getByRole('combobox', { name: 'Trạng thái', exact: true });
  await filter.selectOption('open');
  await expect(cards).toHaveCount(1);
  await expect(card(page, rows[1].title)).toBeVisible();
  await filter.selectOption('completed');
  await expect(cards).toHaveCount(2);
  await expect(completed.getByRole('heading', { name: rows[4].title, exact: true })).toBeVisible();
  await expect(notice).toHaveCount(0);
  await page.goto('/student/exams');
  await expect(cards).toHaveCount(rows.length);
  await expect(card(page, rows[0].title).getByRole('link', { name: 'Tiếp tục làm bài' })).toBeVisible();
  rows[0].attempt!.status = 'submitted';
  await page.evaluate(studentId => window.dispatchEvent(new CustomEvent('student-exam-updated', { detail: { studentId, examId: 'working' } })), fixtureUser.id);
  await expect(completed.getByRole('heading', { name: rows[0].title, exact: true })).toBeVisible();
  await expect(completed.locator('.student-exam-card')).toHaveCount(3);
  await expect(card(page, rows[0].title).getByRole('link', { name: 'Xem bài đã nộp', exact: true })).toHaveAttribute('href', '/student/attempts/attempt-working/result');
  await expect(page.locator('[data-exam-group="current"]')).toHaveCount(0);
  await expect(cards).toHaveCount(rows.length);
  await expect(card(page, rows[1].title)).toBeVisible();
  await expect(notice).toHaveCount(0);
  session.exams = [rows[4]];
  await page.reload();
  await expect(notice).toBeVisible();
  const noticeCard = page.getByRole('status').filter({ hasText: 'Hiện bạn chưa có bài kiểm tra nào cần làm.' });
  await expect(noticeCard).toHaveCSS('border-top-width', '1px');
  expect(await noticeCard.evaluate(el => getComputedStyle(el).boxShadow)).not.toContain('5px 5px 0px');
  await expect(completed.getByRole('heading', { name: rows[4].title, exact: true })).toBeVisible();
  session.exams = [];
  await page.reload();
  await expect(page.getByText('Chưa có bài kiểm tra được giao trong danh sách.', { exact: true })).toBeVisible();
  await expect(notice).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'Xem điểm số / kết quả', exact: true })).toHaveAttribute('href', '/student/grades');
});

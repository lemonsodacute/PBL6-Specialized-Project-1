import { expect, test, type Page } from '@playwright/test';
import type { SupportConversation, SupportMessage } from '../../lib/support-chat';
import { fixtureUser, uiSession } from './ui-fixtures';

async function setupInbox(page: Page, conversations: SupportConversation[] = []) {
  await uiSession(page, 'admin');
  await page.routeWebSocket('**/api/v1/**', () => {});
  await page.context().addCookies([{
    name: 'auth_token',
    value: `fixture.${Buffer.from(JSON.stringify({ role: 'admin' })).toString('base64url')}.fixture`,
    url: process.env.PLAYWRIGHT_BASE_URL ?? 'http://localhost:3000',
  }]);

  await page.route('**/api/v1/chat/conversations?**', route => {
    const headers = {
      'access-control-allow-origin': route.request().headers().origin ?? 'http://localhost:3000',
      'access-control-allow-credentials': 'true',
      'access-control-allow-headers': 'authorization,content-type',
    };
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    return route.fulfill({ headers, json: { data: conversations, meta: { next_cursor: null } } });
  });
}

test('admin message filters stay aligned and usable across viewport widths', async ({ page }, info) => {
  await setupInbox(page);
  await page.goto('/admin/messages', { waitUntil: 'domcontentloaded' });
  const list = page.getByRole('complementary', { name: 'Cuộc trò chuyện', exact: true });
  const search = list.getByRole('searchbox', { name: 'Tìm cuộc trò chuyện' });
  const status = list.getByRole('group', { name: 'Trạng thái cuộc trò chuyện' });
  const filters = list.getByRole('group', { name: 'Lọc cuộc trò chuyện' });
  await expect(search).toBeVisible({ timeout: 30000 });
  await expect(list.getByText('Chưa có yêu cầu hỗ trợ.')).toBeVisible();
  await page.evaluate(() => document.fonts.ready);

  for (const width of [320, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 820 });
    if (width === 320 || width === 1440) {
      await list.screenshot({ path: info.outputPath(`admin-message-filters-${width}.png`), animations: 'disabled' });
    }
    const input = (await search.boundingBox())!;
    for (const group of [status, filters]) {
      const row = (await group.boundingBox())!;
      expect(row.x).toBeCloseTo(input.x, 0);
      expect(row.width).toBeCloseTo(input.width, 0);
      const buttons = await group.getByRole('button').evaluateAll(elements => elements.map(element => {
        const { top, width, height } = element.getBoundingClientRect();
        return { top, width, height };
      }));
      for (const button of buttons) {
        expect(button.top).toBe(buttons[0].top);
        expect(Math.abs(button.width - buttons[0].width)).toBeLessThan(1);
        expect(button.height).toBeGreaterThanOrEqual(width < 768 ? 44 : 36);
      }
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }

  await page.setViewportSize({ width: 320, height: 820 });
  const teacher = filters.getByRole('button', { name: 'Giảng viên' });
  const filterRequest = page.waitForRequest(request => new URL(request.url()).searchParams.get('filter') === 'teacher');
  await teacher.click();
  await filterRequest;
  await expect(teacher).toHaveAttribute('aria-pressed', 'true');
  await expect(status.getByRole('button', { name: 'Đang hỗ trợ' })).toHaveAttribute('aria-pressed', 'false');
  const searchRequest = page.waitForRequest(request => {
    const params = new URL(request.url()).searchParams;
    return params.get('q') === 'Nguyễn' && params.get('filter') === 'teacher';
  });
  await search.fill('Nguyễn');
  await searchRequest;
  await expect(list.getByText('Không có cuộc trò chuyện phù hợp.')).toBeVisible();
});

test('admin inbox and message history use the page scrollbar', async ({ page }, info) => {
  await page.setViewportSize({ width: 1440, height: 680 });
  const conversations: SupportConversation[] = Array.from({ length: 16 }, (_, index) => ({
    id: `conversation-${index + 1}`,
    owner: { id: `teacher-${index + 1}`, full_name: `Giảng viên ${index + 1}`, email: `teacher${index + 1}@example.com`, role: 'teacher', student_code: null },
    created_at: '2026-11-10T07:00:00Z', last_message_at: null, last_message: null, unread_count: 1, support_case: null,
  }));
  await setupInbox(page, conversations);
  const conversation = conversations.at(-1)!;
  const messages: SupportMessage[] = Array.from({ length: 12 }, (_, index) => ({
    id: `message-${index + 1}`, conversation_id: conversation.id, sender_id: conversation.owner.id,
    client_id: `message-client-${index + 1}`, body: `Nội dung hỗ trợ số ${index + 1}`,
    created_at: `2026-11-10T07:${String(index + 1).padStart(2, '0')}:00Z`, read_at: null, kind: 'message',
  }));
  await page.route(`**/api/v1/chat/conversations/${conversation.id}/**`, route => {
    const request = route.request();
    const headers = {
      'access-control-allow-origin': request.headers().origin ?? 'http://localhost:3000',
      'access-control-allow-credentials': 'true',
      'access-control-allow-headers': 'authorization,content-type',
      'access-control-allow-methods': 'GET,POST,OPTIONS',
    };
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    if (request.method() === 'POST') {
      if (request.url().endsWith('/read')) return route.fulfill({ headers, json: { data: {} } });
      const { body, client_id } = request.postDataJSON();
      const sent: SupportMessage = {
        ...messages[0], id: client_id, client_id, sender_id: fixtureUser.id,
        body, created_at: '2026-11-10T07:15:00Z',
      };
      messages.push(sent);
      return route.fulfill({ headers, json: { data: sent } });
    }
    const older = new URL(request.url()).searchParams.has('before');
    return route.fulfill({ headers, json: older
      ? { data: [{ ...messages[0], id: 'earlier-message', body: 'Tin nhắn trước đó', created_at: conversation.created_at }], meta: { next_cursor: null } }
      : { data: messages, meta: { next_cursor: 'history-cursor' } } });
  });
  await page.goto('/admin/messages', { waitUntil: 'domcontentloaded' });
  const list = page.getByRole('complementary', { name: 'Cuộc trò chuyện', exact: true });
  const openConversation = list.getByRole('button', { name: /Giảng viên 16/ });
  await expect(openConversation).toBeAttached();
  await openConversation.scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => scrollY)).toBeGreaterThan(0);
  expect(await openConversation.locator('..').evaluate(el => el.scrollTop)).toBe(0);

  await openConversation.click();
  const log = page.getByRole('log', { name: 'Tin nhắn' });
  const first = log.getByText(messages[0].body, { exact: true });
  const latest = log.getByText(messages.at(-1)!.body, { exact: true });
  await expect(first).toBeInViewport();
  expect(await log.evaluate(el => el.scrollHeight - el.clientHeight)).toBeLessThanOrEqual(1);
  expect(await page.evaluate(() => scrollY)).toBeLessThan(200);
  await page.screenshot({ path: info.outputPath('admin-inbox-page-scroll.png') });

  const read = page.waitForRequest(request => request.method() === 'POST' && request.url().endsWith(`/${conversation.id}/read`));
  await latest.scrollIntoViewIfNeeded();
  await expect(latest).toBeInViewport();
  await read;
  expect(await log.evaluate(el => el.scrollTop)).toBe(0);
  expect(await page.evaluate(() => scrollY)).toBeGreaterThan(200);
  await log.getByRole('button', { name: 'Tải tin nhắn cũ hơn' }).click();
  await expect(log.getByText('Tin nhắn trước đó')).toBeAttached();
  await page.getByRole('textbox', { name: 'Nhập tin nhắn' }).fill('Đã kiểm tra yêu cầu.');
  await page.getByRole('button', { name: 'Gửi', exact: true }).click();
  await expect(log.getByText('Đã kiểm tra yêu cầu.', { exact: true })).toBeInViewport();

  await page.setViewportSize({ width: 320, height: 680 });
  await latest.scrollIntoViewIfNeeded();
  await expect(latest).toBeInViewport();
  const back = page.getByRole('button', { name: 'Quay lại danh sách' });
  await expect(back).toBeInViewport();
  await back.click();
  await expect(openConversation).toBeFocused();
  await expect(openConversation).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
});

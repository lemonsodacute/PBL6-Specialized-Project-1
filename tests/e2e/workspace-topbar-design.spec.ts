import { expect, test, type Page, type Locator } from '@playwright/test';
import { classPagesSession } from './class-pages-design-fixture';
import { fixtureUser } from './ui-fixtures';

const roles = ['student', 'teacher', 'admin'] as const;
const routes = { student: '/student/live-classes', teacher: '/dashboard/classes', admin: '/admin/settings' };

async function setup(page: Page, role: typeof roles[number], notificationCount = 2) {
  await classPagesSession(page, role);
  await page.routeWebSocket('**/api/v1/**', () => {});
  const state = { count: 2, writes: 0 };
  await page.route('**/api/v1/notifications**', async route => {
    const request = route.request();
    const headers = { 'access-control-allow-origin': request.headers().origin ?? 'http://localhost:3000',
      'access-control-allow-credentials': 'true', 'access-control-allow-headers': 'authorization,content-type', 'access-control-allow-methods': 'GET,PATCH,OPTIONS' };
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    if (request.method() === 'PATCH') { state.writes++; state.count = 0; }
    const items = Array.from({ length: notificationCount }, (_, index) => {
      const n = index + 1;
      return {
        id: `notification-${n}`, type: 'exam_summary', title: `Thông báo ${n}`, message: 'Thông báo kiểm tra giao diện.',
        is_read: n > 2 || state.count === 0, created_at: '2026-10-29T01:00:00Z', severity: null,
        related_exam_id: null, related_attempt_id: null, related_student_id: null,
      };
    });
    const json = request.url().includes('unread-count') ? { data: { count: state.count } }
      : { data: items, meta: { total: items.length, page: 1, limit: 8 } };
    return route.fulfill({ headers, json });
  });
  return state;
}
function luminance(color: string) {
  const c = color.match(/[\d.]+/g)!.slice(0, 3).map(Number).map(v => v / 255).map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
  return .2126 * c[0] + .7152 * c[1] + .0722 * c[2];
}
async function checkContrast(locator: Locator) {
  const colors = await locator.evaluate(el => {
    const ink = getComputedStyle(el).color;
    let bg = getComputedStyle(el).backgroundColor;
    for (let parent = el.parentElement; bg === 'rgba(0, 0, 0, 0)' && parent; parent = parent.parentElement) {
      bg = getComputedStyle(parent).backgroundColor;
    }
    return { ink, bg };
  });
  const a = luminance(colors.ink), b = luminance(colors.bg);
  expect((Math.max(a, b) + .05) / (Math.min(a, b) + .05)).toBeGreaterThanOrEqual(4.5);
}
async function withinViewport(locator: Locator, width: number) {
  const box = (await locator.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(width);
  return box;
}

for (const role of roles) for (const theme of ['light', 'dark'] as const) {
  test(`${role} compact topbar fits desktop, tablet and mobile in ${theme} mode`, async ({ page }, info) => {
    test.setTimeout(90000);
    await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
    await setup(page, role);
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(routes[role], { waitUntil: 'domcontentloaded' });
    const bar = page.locator('header.topbar');
    const bell = bar.getByRole('button', { name: 'Thông báo, 2 chưa đọc', exact: true });
    const account = bar.getByRole('button', { name: `Tài khoản của ${fixtureUser.full_name}`, exact: true });
    await expect(bell).toBeVisible({ timeout: 30000 });
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    await expect(bar.getByText(/Khu vực/)).toHaveCount(0);
    await expect(bell.locator('.notification-count')).toHaveText('2');
    for (const control of [bell, account]) {
      await checkContrast(control);
    }
    if (theme === 'dark') {
      await checkContrast(bell.locator('.notification-count'));
      await account.focus();
      await expect(account).toHaveCSS('outline-color', 'rgb(112, 222, 209)');
      await account.blur();
    }
    await expect(account.locator('strong')).toHaveText(fixtureUser.full_name);
    await expect(account.locator('small')).toHaveText(fixtureUser.email);
    await page.evaluate(() => document.fonts.ready);
    for (const width of [1440, 1024, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 950 });
      const mobile = width < 640;
      await expect(bar).toHaveCSS('height', mobile ? '56px' : '58px');
      await expect(bar).toHaveCSS('border-radius', '18px');
      const { barBox, bellBox, accountBox, menuBox } = await bar.evaluate(el => ({
        barBox: el.getBoundingClientRect().toJSON(),
        bellBox: el.querySelector('.notification-bell')!.getBoundingClientRect().toJSON(),
        accountBox: el.querySelector('.topbar-user > button')!.getBoundingClientRect().toJSON(),
        menuBox: el.querySelector('.shell-menu-button')!.getBoundingClientRect().toJSON(),
      }));
      expect(barBox.left).toBeGreaterThanOrEqual(0);
      expect(barBox.right).toBeLessThanOrEqual(width);
      expect(bellBox.right + 8).toBeLessThanOrEqual(accountBox.left);
      const controls = width < 1024 ? [bellBox, accountBox, menuBox] : [bellBox, accountBox];
      for (const box of controls) {
        expect(box.height).toBeGreaterThanOrEqual(44);
        expect(box.width).toBeGreaterThanOrEqual(44);
        expect(box.top).toBeGreaterThanOrEqual(barBox.top);
        expect(box.bottom).toBeLessThanOrEqual(barBox.bottom);
        expect(box.left).toBeGreaterThanOrEqual(barBox.left);
        expect(box.right).toBeLessThanOrEqual(barBox.right);
      }
      expect(barBox.right - accountBox.right).toBeLessThanOrEqual(24);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
      if (width === 1440 || width === 390) {
        await bar.screenshot({
          path: info.outputPath(`${role}-${width}-${theme}.png`),
          animations: 'disabled',
        });
      }
    }
    await account.focus();
    await expect(account).toHaveCSS('outline-style', 'solid');
    expect(errors).toEqual([]);
  });
}

for (const role of roles) for (const width of [1440, 390, 320]) {
  test(`${role} notification and account behavior at ${width}px`, async ({ page }, info) => {
    test.setTimeout(90000);
    const height = width === 320 ? 480 : 900;
    await page.setViewportSize({ width, height });
    const state = await setup(page, role, width === 320 ? 8 : 2);
    await page.goto(routes[role], { waitUntil: 'domcontentloaded' });
    const bar = page.locator('header.topbar');
    const bell = bar.locator('.notification-bell');
    const account = page.getByRole('button', { name: `Tài khoản của ${fixtureUser.full_name}`, exact: true });
    const menu = page.getByRole('menu', { name: 'Tài khoản', exact: true });
    const drawerButton = bar.getByRole('button', { name: 'Mở menu', exact: true });
    await expect(bell).toHaveAttribute('aria-label', 'Thông báo, 2 chưa đọc', { timeout: 30000 });
    await bell.focus(); await page.keyboard.press('Enter');
    const panel = page.getByRole('region', { name: 'Thông báo', exact: true });
    await expect(panel.getByRole('heading')).toBeFocused();
    const footer = panel.getByRole('link', { name: 'Xem tất cả thông báo' });
    await expect(footer).toHaveAttribute('href', '/notifications');
    if (width === 320) {
      const list = panel.locator('[data-notification-list]');
      await expect(list.locator('button')).toHaveCount(8);
      const box = await withinViewport(panel, width);
      const header = (await bar.boundingBox())!;
      expect(box.y).toBeGreaterThanOrEqual(header.y + header.height);
      expect(box.y + box.height).toBeLessThanOrEqual(height - 16);
      expect(box.height).toBeLessThanOrEqual(height * 0.6);
      expect(await list.evaluate(el => el.scrollHeight > el.clientHeight && el.scrollWidth <= el.clientWidth)).toBe(true);
      await list.locator('button').last().scrollIntoViewIfNeeded();
      await expect(list.locator('button').last()).toBeInViewport({ ratio: 1 });
      await expect(footer).toBeInViewport({ ratio: 1 });
      await list.locator('button').first().scrollIntoViewIfNeeded();
      await drawerButton.click({ trial: true });
      await page.screenshot({ path: info.outputPath(`${role}-notifications-320.png`) });
      await account.click();
      await expect(panel).toHaveCount(0);
      await expect(menu).toBeVisible();
      const accountBox = await withinViewport(menu.locator('..'), width);
      const currentHeader = (await bar.boundingBox())!;
      expect(accountBox.y).toBeGreaterThanOrEqual(currentHeader.y + currentHeader.height);
      expect(accountBox.y + accountBox.height).toBeLessThanOrEqual(height);
      await expect(menu.getByRole('menuitem', { name: 'Đăng xuất' })).toBeInViewport({ ratio: 1 });
      await drawerButton.click({ trial: true });
      await page.screenshot({ path: info.outputPath(`${role}-account-320.png`) });
      await bell.click();
      await expect(menu).toHaveCount(0);
      await expect(panel).toBeVisible();
    } else {
      await withinViewport(panel, width);
    }
    await panel.getByRole('button', { name: 'Đánh dấu tất cả đã đọc' }).click();
    await expect(bell).toHaveAttribute('aria-label', 'Thông báo');
    await expect(bell.locator('.notification-count')).toHaveCount(0);
    expect(state.writes).toBe(1);
    await page.keyboard.press('Escape');
    await expect(panel).toHaveCount(0); await expect(bell).toBeFocused();
    await account.focus(); await page.keyboard.press('ArrowDown');
    await expect(menu.getByRole('menuitem').first()).toBeFocused();
    await withinViewport(menu.locator('..'), width);
    await expect(menu.locator('..')).toContainText(fixtureUser.full_name);
    await expect(menu.locator('..')).toContainText(fixtureUser.email);
    if (role !== 'admin') await expect(menu.getByRole('menuitem').first()).toHaveAttribute('href', `/${role}/profile`);
    await page.keyboard.press('End');
    await expect(menu.getByRole('menuitem', { name: 'Đăng xuất' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(menu).toHaveCount(0); await expect(account).toBeFocused();
    await account.click();
    const widthOfBar = (await bar.boundingBox())!.width;
    await bar.click({ position: { x: widthOfBar / 2, y: 3 } });
    await expect(menu).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Open Next.js Dev Tools', exact: true })).toBeHidden();
    if (width < 1024) {
      await page.getByRole('button', { name: 'Mở menu', exact: true }).click();
      const drawer = page.getByRole('dialog', { name: 'Menu điều hướng' });
      await expect(drawer).toBeVisible();
      await expect(drawer).toHaveCSS('border-radius', '24px');
      await drawer.getByRole('button', { name: 'Đóng menu', exact: true }).click();
      await expect(drawer).toHaveCount(0);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  });
}

test('student topbar names the current page like the other roles', async ({ page }) => {
  test.setTimeout(120000);
  await setup(page, 'student');
  const names = {
    '/student': 'Trang chủ', '/student/classes': 'Lớp học phần', '/student/live-classes': 'Lớp học trực tuyến',
    '/student/exams': 'Làm kiểm tra', '/student/history': 'Lịch sử làm bài', '/student/grades': 'Điểm số / Kết quả',
    '/student/notebook': 'Sổ tay câu sai', '/student/reviews': 'Phúc khảo & giải trình', '/student/profile': 'Hồ sơ sinh viên',
    '/student/settings': 'Cài đặt', '/student/help': 'Trợ giúp', '/notifications': 'Thông báo',
  };
  for (const [path, name] of Object.entries(names)) {
    await page.goto(path, { waitUntil: 'domcontentloaded' });
    const current = page.getByRole('navigation', { name: 'Vị trí hiện tại', exact: true }).locator('[aria-current="page"]');
    await expect(current).toHaveText(name, { timeout: 30000 });
    for (const width of [1440, 390, 320]) {
      await page.setViewportSize({ width, height: 900 });
      await expect(current).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    }
  }
});

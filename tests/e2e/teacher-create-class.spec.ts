import { expect, test } from '@playwright/test';
import { classPagesSession, classDesignRows } from './class-pages-design-fixture';

for (const width of [390, 1440]) {
  test(`teacher creates own class and can add members at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const state = await classPagesSession(page);
    state.classes.length = 0;
    const requests: unknown[] = [];
    await page.route('**/api/v1/classes', async route => {
      if (route.request().method() !== 'POST') return route.fallback();
      const body = route.request().postDataJSON();
      requests.push(body);
      const data = { ...classDesignRows[0], ...body, id: 'class-new', students_count: 0 };
      state.classes.push(data);
      await route.fulfill({ json: { data } });
    });
    await page.route('**/api/v1/classes/class-new/enrollments**', route =>
      route.fulfill({ json: { data: [], meta: { total: 0, page: 1, limit: 20 } } }));
    await page.goto('/dashboard/classes');
    const create = page.getByRole('button', { name: 'Tạo lớp học', exact: true });
    await create.click();
    const dialog = page.getByRole('dialog', { name: 'Tạo lớp học' });
    const submit = dialog.getByRole('button', { name: 'Tạo lớp', exact: true });
    const name = dialog.getByLabel('Tên lớp học');
    await name.fill('   ');
    await expect(submit).toBeDisabled();
    await name.fill('  Cơ sở dữ liệu  ');
    await dialog.getByLabel('Mô tả').fill('  Nhóm 2  ');
    expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
    await submit.click();
    await expect(page).toHaveURL(/\/dashboard\/classes\/class-new$/);
    await expect(page.getByRole('button', { name: 'Thêm thành viên' })).toBeVisible();
    expect(requests).toEqual([{ name: 'Cơ sở dữ liệu', description: 'Nhóm 2' }]);
    await page.getByRole('link', { name: 'Quay lại danh sách lớp' }).click();
    await expect(page.getByRole('link', { name: 'Mở lớp Cơ sở dữ liệu' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  });
}

test('failed request keeps the draft, cancelling clears it', async ({ page }) => {
  const state = await classPagesSession(page);
  state.actionStatus = 403;
  await page.goto('/dashboard/classes');
  const open = page.getByRole('button', { name: 'Tạo lớp học', exact: true });
  await open.click();
  const dialog = page.getByRole('dialog', { name: 'Tạo lớp học' });
  await dialog.getByLabel('Tên lớp học').fill('Lớp nháp');
  await dialog.getByRole('button', { name: 'Tạo lớp', exact: true }).click();
  await expect(dialog.getByRole('alert')).toContainText('không có quyền');
  await expect(dialog.getByLabel('Tên lớp học')).toHaveValue('Lớp nháp');
  expect(state.requests.find(item => item.method === 'POST')?.body).toEqual({ name: 'Lớp nháp', description: null });
  await dialog.getByRole('button', { name: 'Hủy' }).click();
  await open.click();
  await expect(dialog.getByLabel('Tên lớp học')).toHaveValue('');
});

test('students do not see teacher class creation', async ({ page }) => {
  await classPagesSession(page, 'student');
  await page.goto('/student/classes');
  await expect(page.locator('[data-student-class]').first()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Tạo lớp học' })).toHaveCount(0);
});

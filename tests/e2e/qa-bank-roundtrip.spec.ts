import { expect, test } from '@playwright/test';
import fs from 'node:fs';

test('QA teacher persists a bank name containing punctuation and literal formatting text', async ({ page }) => {
  test.skip(process.env.RELEASE_REAL_E2E !== '1', 'Requires the isolated QA seed');
  const demo = JSON.parse(fs.readFileSync('backend/private/release-qa/demo-accounts.json', 'utf8'));
  expect(demo.database).toMatch(/^ai_procto_release_qa_[0-9a-f]{16}$/);
  const label = "QA O'Brien 100%_ <b>lecture</b> " + Date.now();
  await page.goto('/login');
  await page.getByLabel('Email', { exact: true }).fill(demo.actors.teacher.email);
  await page.getByLabel('Mật khẩu', { exact: true }).fill(demo.actors.teacher.password);
  await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await page.goto('/dashboard/question-banks');
  await page.getByRole('button', { name: '+ Tạo ngân hàng' }).click();
  await page.getByLabel('Tên ngân hàng').fill(label);
  await page.getByRole('button', { name: 'Xác nhận' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Đã tạo ngân hàng' })).toBeVisible();
  await page.reload();
  await page.getByRole('searchbox', { name: 'Tìm ngân hàng câu hỏi' }).fill(label);
  const card = page.getByRole('article').filter({ has: page.getByRole('link', { name: label, exact: true }) });
  await expect(card).toHaveCount(1);
  await expect(card.locator('h3 b')).toHaveCount(0);
  await expect(card.getByRole('heading')).toHaveText(label);
});

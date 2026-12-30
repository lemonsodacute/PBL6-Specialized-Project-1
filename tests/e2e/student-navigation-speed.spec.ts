import { expect, test } from '@playwright/test';
import { uiSession } from './ui-fixtures';

test('student menu shares one list request per navigation and gets fresh grades on return', async ({ page }) => {
  const fixture = await uiSession(page, 'student');
  const gradeRequests: URL[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (request.method() === 'GET' && url.pathname.endsWith('/attempts/mine')) gradeRequests.push(url);
  });
  const row = {
    id: 'submitted-attempt', exam_id: 'exam-1', exam_title: 'Cấu trúc dữ liệu',
    attempt_number: 1, status: 'submitted', score: 7, max_score: 10, classes: [],
    started_at: '2026-10-12T03:00:00Z', submitted_at: '2026-10-12T03:30:00Z',
  };
  fixture.attempts = [row];
  await page.goto('/student/classes');
  const menu = page.getByRole('navigation', {name: 'Điều hướng sinh viên'});
  const grades = menu.locator('a[href="/student/grades"]');
  await grades.hover();
  expect(gradeRequests).toHaveLength(0);
  await grades.click();
  const rows = page.getByRole('region', {name: 'Điểm số / Kết quả'}).locator('tbody tr');
  await expect(rows.first()).toContainText(row.exam_title);
  expect(gradeRequests).toHaveLength(1);
  expect(gradeRequests[0].searchParams.get('summary_only')).toBe('true');
  expect(gradeRequests[0].searchParams.get('completed_only')).toBe('true');
  await menu.locator('a[href="/student/classes"]').click();
  await expect(page.getByRole('searchbox', {name: 'Tìm học phần'})).toBeVisible();
  fixture.attempts = [{ ...row, exam_title: 'Bài thi vừa chấm', score: 8 }];
  await grades.click();
  await expect(rows.first()).toContainText('Bài thi vừa chấm');
  expect(gradeRequests).toHaveLength(2);
});

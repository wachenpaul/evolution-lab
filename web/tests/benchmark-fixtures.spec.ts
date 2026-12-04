import { expect, test, type Page } from '@playwright/test';

async function publicField(page: Page, name: string) {
  const field = page.getByText(name, { exact: true });
  return field.evaluate((element) => element.nextElementSibling?.textContent ?? '');
}

async function submit(page: Page, action: string) {
  const response = page.waitForResponse((result) => result.request().method() === 'POST' &&
    result.url().includes('/browser-fixtures/'));
  await page.getByRole('button', { name: action }).click();
  expect((await response).status()).toBe(200);
}

test('completes two local browser tasks and verifies fresh independent state', async ({ page }) => {
  const checks = () => page.request.get('/fixture-checks').then((response) => response.json());
  expect(await checks()).toEqual({ triage: false, 'fresh-triage': false, calendar: false });

  await page.goto('/browser-fixtures/triage/');
  await expect(page.getByRole('heading', { name: 'Issue triage' })).toBeVisible();
  await page.getByLabel('Claim', { exact: true }).fill(await publicField(page, 'Assignee'));
  await submit(page, 'Apply claim');
  await page.getByLabel('Prioritize', { exact: true }).fill(await publicField(page, 'Required priority'));
  await submit(page, 'Apply prioritize');
  await expect.poll(checks).toEqual({ triage: true, 'fresh-triage': false, calendar: false });

  await page.goto('/browser-fixtures/calendar/');
  await expect(page.getByRole('heading', { name: 'Calendar booking' })).toBeVisible();
  await page.getByLabel('Book start', { exact: true }).fill(await publicField(page, 'Requested start'));
  await submit(page, 'Apply book start');
  await expect.poll(checks).toEqual({ triage: true, 'fresh-triage': false, calendar: true });

  const reset = await page.request.post('/fixture-checks/reset');
  expect(await reset.json()).toEqual({ triage: false, 'fresh-triage': false, calendar: false });
});

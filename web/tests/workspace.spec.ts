import { expect, test, type Page } from '@playwright/test';

const token = 'local-browser-test-token-not-a-credential';

async function connect(page: Page) {
  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await page.getByLabel('Operator token').fill(token);
  await page.getByRole('button', { name: 'Connect token' }).click();
}

test('opens the actual fixture archive and replays its run', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  await expect(page.getByText('Operator access required', { exact: true })).toBeVisible();
  await connect(page);
  await page.getByRole('link', { name: 'Overview', exact: true }).click();
  await page.getByLabel('Selected run').selectOption('reference-suite');
  await expect(page.getByText('Synthetic fixtures', { exact: true })).toBeVisible();
  await page.getByRole('link', { name: 'Live session', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Live session', exact: true })).toBeVisible();
  await expect(page.getByRole('list', { name: 'Run events' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Archived activity' })).toBeVisible();
  await expect(page.getByRole('cell', { name: 'Job finished', exact: true }).first()).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Observer summary' })).toBeVisible();
  await page.getByText('Source events', { exact: true }).first().click();
  await expect(page.getByText('#1 fixture-0001', { exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Training opportunities' })).toBeVisible();
  await expect(page.getByRole('cell', { name: 'Repeated read', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Pause replay' }).click();
  await expect(page.getByRole('button', { name: 'Follow events' })).toBeVisible();
  await page.getByRole('button', { name: 'Replay from start' }).click();
  await expect(page.getByRole('list', { name: 'Run events' })).toBeVisible();
  await page.getByRole('link', { name: 'Artifacts', exact: true }).click();
  await page.getByRole('button', { name: 'Preview fixture-report.json' }).click();
  await expect(page.locator('pre').getByText(/"valid": 45/)).toBeVisible();
  const pendingDownload = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download fixture-report.json' }).click();
  expect((await pendingDownload).suggestedFilename()).toBe('fixture-report.json');
});

test('confirms a stop and displays the server acknowledgement', async ({ page }) => {
  await page.goto('/');
  await connect(page);
  await page.getByRole('link', { name: 'Experiment control', exact: true }).click();
  await page.getByLabel('Selected run').selectOption('operator-control');
  await expect(page.getByRole('button', { name: 'Start', exact: true })).toBeDisabled();
  await page.getByLabel('Admission slots').fill('1');
  await page.getByRole('button', { name: 'Apply slots' }).click();
  await expect(page.getByText('Server acknowledgement received at revision 3.', { exact: false })).toBeVisible();
  await page.getByRole('button', { name: 'Stop', exact: true }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.getByLabel('Operator reason').fill('Browser fixture stop');
  await page.getByRole('button', { name: 'Confirm stop' }).click();
  await expect(page.getByText('Server acknowledgement received at revision 4.', { exact: false })).toBeVisible();
  const control = await page.request.get('/api/v1/runs/operator-control/control', {
    headers: { Authorization: `Bearer ${token}` },
  });
  expect((await control.json()).state).toBe('STOPPING');
});

test('keeps the active view and keyboard focus at a narrow viewport', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/#/benchmarks');
  // At this width the navigation lives in a sheet behind the sidebar toggle, which closes after each navigation.
  await page.getByRole('button', { name: 'Toggle Sidebar' }).click();
  await connect(page);
  await page.getByRole('button', { name: 'Toggle Sidebar' }).click();
  await page.getByRole('dialog').getByRole('link', { name: 'Benchmarks', exact: true }).click();
  await expect(page.getByRole('dialog')).toBeHidden();
  const heading = page.getByRole('heading', { name: 'Benchmarks', exact: true });
  await expect(heading).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Benchmark factory', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Review synthetic-workflow', exact: true })).toBeVisible();
  await page.getByLabel('Selected run').selectOption('reference-suite');
  await expect(page.getByRole('heading', { name: 'Curriculum', exact: true })).toBeVisible();
  const frontier = page.getByRole('row').filter({ hasText: 'Calendar booking' }).filter({ hasText: 'L1' });
  await expect(frontier.getByRole('cell', { name: '2 of 2', exact: true })).toBeVisible();
  await expect(frontier.getByRole('cell', { name: 'Collect more', exact: true })).toBeVisible();
  await page.getByRole('link', { name: 'Skip to workspace' }).focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('#workspace-main')).toBeFocused();
  await expect(heading).toBeVisible();
  await page.getByRole('button', { name: /Switch to .* theme/ }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test('requires an explicit operator decision after independent draft validation', async ({ page }) => {
  await page.goto('/');
  await connect(page);
  await page.getByRole('link', { name: 'Benchmarks', exact: true }).click();
  await page.getByRole('button', { name: 'Review synthetic-workflow' }).click();
  await expect(page.getByRole('heading', { name: 'Benchmark review' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Record decision' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Review validated-workflow' }).click();
  await page.getByRole('combobox', { name: 'Review decision', exact: true }).selectOption('approve');
  await expect(page.getByRole('button', { name: 'Record decision' })).toBeDisabled();
  await page.getByLabel('Confirm review decision').check();
  await page.getByRole('button', { name: 'Record decision' }).click();
  await expect(page.getByText('Decision recorded at revision 4.')).toBeVisible();
});

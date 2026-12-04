import { defineConfig, devices } from '@playwright/test';
import { fileURLToPath } from 'node:url';

const port = 18765;
const baseURL = `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: './tests',
  fullyParallel: false,
  workers: 1,
  use: {
    baseURL,
    ...devices['Desktop Chrome'],
    launchOptions: { executablePath: process.env.EVOLUTION_LAB_CHROMIUM || undefined },
  },
  webServer: {
    command: `npm --prefix web run build && python -m web.tests.serve_fixture --port ${port}`,
    cwd: fileURLToPath(new URL('../', import.meta.url)),
    url: `${baseURL}/api/v1/health`,
    timeout: 60_000,
    reuseExistingServer: false,
    stdout: 'ignore',
    stderr: 'pipe',
  },
});

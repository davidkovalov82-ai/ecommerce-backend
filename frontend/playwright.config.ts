import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './e2e',
  outputDir: process.env.PLAYWRIGHT_OUTPUT_DIR ?? 'test-results',
  timeout: 60_000,
  expect: {
    timeout: 10_000,
  },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [
    ['list'],
    ['html', { open: 'never', outputFolder: process.env.PLAYWRIGHT_REPORT_DIR ?? 'playwright-report' }],
  ],
  use: {
    baseURL: process.env.STOREFRONT_URL ?? 'http://127.0.0.1:28300',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
});

const { defineConfig } = require('@playwright/test');

module.exports = defineConfig({
  testDir: '.',
  testMatch: 'batch_h.spec.js',
  timeout: 90000,
  expect: { timeout: 20000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list'], ['json', { outputFile: process.env.SCRAPESCOUT_H_BROWSER_REPORT || 'playwright-report.json' }]],
  use: {
    baseURL: process.env.SCRAPESCOUT_FRONTEND_URL,
    browserName: 'chromium',
    ignoreHTTPSErrors: true,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
  },
});

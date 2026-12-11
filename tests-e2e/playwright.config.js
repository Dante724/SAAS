// Playwright config for the technician PWA. Boots the FastAPI app with a demo
// seed and runs the specs against it. Chromium is launched with a fixed remote
// debugging port so the Lighthouse spec can attach.
const { defineConfig, devices } = require('@playwright/test');

const PORT = process.env.E2E_PORT || 8000;
const BASE = `http://localhost:${PORT}`;

module.exports = defineConfig({
  testDir: '.',
  timeout: 60000,
  expect: { timeout: 10000 },
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['github'], ['list']] : 'list',
  use: {
    baseURL: BASE,
    trace: 'on-first-retry',
    // Pixel-2 sized viewport by default (mobile-first surface).
    ...devices['Pixel 5'],
  },
  projects: [
    { name: 'mobile', testIgnore: /phase2\.spec/, use: { ...devices['Pixel 5'] } },
    // iPad viewport/touch, but on Chromium: the workflow installs only Chromium (and Lighthouse
    // attaches to it), while the iPad descriptor would otherwise launch WebKit.
    { name: 'tablet', testIgnore: /phase2\.spec/, use: { ...devices['iPad (gen 7)'], browserName: 'chromium' } },
    // The back-office screens (work orders, contacts, finance) are desktop-first.
    { name: 'desktop', testMatch: /phase2\.spec/, use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } },
  ],
  webServer: {
    command:
      `SEED_DEMO=true SECRET_KEY=${process.env.SECRET_KEY || 'ci-e2e-secret-key-min-32-chars-long-000'} ` +
      `python3 -m uvicorn main:app --port ${PORT}`,
    cwd: '..',
    url: `${BASE}/api/health`,
    // The e2e workflow starts the app itself (Lighthouse needs it up first), so reuse it.
    reuseExistingServer: true,
    timeout: 60000,
  },
});

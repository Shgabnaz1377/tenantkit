// End-to-end tests: the real Vue app, through Vite's proxy, against a real
// Django server and database seeded with the demo data.
//
//   E2E_PYTHON=../backend/.venv/bin/python npm run test:e2e
//
// The database is reset on every run, so it is a separate one (see e2e/env.js):
// a throwaway SQLite file by default. CI sets E2E_DATABASE_URL to PostgreSQL
// with an ordinary role, so row-level security is on there.
import { defineConfig, devices } from '@playwright/test'
import { backendDir, backendEnv, python } from './e2e/env.js'

const chrome = process.env.E2E_CHROME // Use an installed Chrome instead of Playwright's.

export default defineConfig({
  testDir: 'e2e',
  globalSetup: './e2e/global-setup.js',
  // The tests share one seeded database and some of them change it.
  workers: 1,
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: 'http://localhost:5173',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    ...devices['Desktop Chrome'],
    launchOptions: chrome ? { executablePath: chrome } : {},
  },
  webServer: [
    {
      command: `${python} manage.py runserver 127.0.0.1:8000 --noreload`,
      cwd: backendDir,
      url: 'http://127.0.0.1:8000/api/health/ready/',
      env: backendEnv,
      // Never reuse: a server on another database would see none of the seeded data.
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      // The production build, not the dev server: the dev server can reload the
      // page mid-test when it discovers a dependency to optimize.
      command: 'npm run build && npx vite preview --port 5173 --strictPort',
      url: 'http://localhost:5173',
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
})

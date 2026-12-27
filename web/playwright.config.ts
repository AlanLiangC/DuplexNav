import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: 'tests',
  timeout: 40000,
  expect: { timeout: 11000 },
  workers: 1,
  reporter: 'line',
  use: {
    baseURL: process.env.DUPLEX_BASE_URL ?? 'http://127.0.0.1:7861',
    locale: 'zh-CN',
    launchOptions: { executablePath: process.env.CHROMIUM, args: ['--disable-dev-shm-usage'] },
    viewport: { width: 1440, height: 900 },
    screenshot: 'only-on-failure',
  },
})

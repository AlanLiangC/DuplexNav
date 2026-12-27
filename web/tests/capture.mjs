import { chromium } from '@playwright/test'
import fs from 'node:fs'
import { createHmac, randomBytes } from 'node:crypto'
import path from 'node:path'
const dir = process.env.DUPLEX_LOCAL ?? path.resolve('../.local')
const base = process.env.DUPLEX_BASE_URL ?? 'http://127.0.0.1:7861'
const key = fs.readFileSync(path.join(dir, 'console.key'), 'utf8').trim()
const out = process.env.SCREENSHOTS ?? path.resolve('../artifacts/verification/web')
fs.mkdirSync(out, { recursive: true })
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM,
  headless: true,
  args: ['--disable-dev-shm-usage'],
})
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
  page.on('pageerror', (err) => console.log('pageerror', err.message))
  page.on('console', (msg) => {
    if (msg.type() === 'error' && !msg.text().includes('401'))
      console.log('console', msg.text().slice(0, 180))
  })
  page.on('response', (r) => {
    if (r.status() >= 400 && r.status() !== 401) console.log(r.status(), new URL(r.url()).pathname)
  })
  const shot = async (name, fullPage = false) => {
    await page.evaluate(() => document.fonts.ready)
    await page.waitForTimeout(460)
    const size = await page.evaluate(() => [document.body.scrollWidth, document.body.scrollHeight])
    console.log(name, size)
    await page.screenshot({ path: path.join(out, name + '.png'), fullPage })
  }
  const nonce = randomBytes(24).toString('hex')
  const proof = createHmac('sha256', key)
    .update('console-proof-v1\0' + nonce)
    .digest('hex')
  const check = await page.request.get(base + '/v1/health', {
    headers: { 'X-Duplex-Challenge': nonce },
    maxRedirects: 0,
  })
  if (
    check.status() !== 401 ||
    check.headers()['x-duplex-proof'] !== proof ||
    (await check.json()).detail !== '请登录后访问'
  )
    throw Error('Expected a private DuplexNav gateway')
  const response = await page.request.post(base + '/v1/login', {
    maxRedirects: 0,
    data: { key },
    headers: { 'X-Duplex-Client': 'cli' },
  })
  if (!response.ok()) throw Error('Could not sign in')
  await page.goto(base)
  await page.locator('.camera img').first().waitFor()
  await page.locator('.short-list img').first().waitFor()
  await page.waitForFunction(
    () => document.querySelectorAll('img').length >= 8 && [...document.images].every((img) => img.complete),
  )
  await shot('desk', true)
  await page.setViewportSize({ width: 390, height: 844 })
  await shot('mobile', true)
  await page.setViewportSize({ width: 1280, height: 720 })
  await shot('laptop')
  if (process.argv.includes('--more')) {
    for (const [width, height] of [
      [1024, 768],
      [820, 1180],
      [360, 780],
      [320, 640],
    ]) {
      await page.setViewportSize({ width, height })
      await shot('desk' + width, true)
    }
    await page.setViewportSize({ width: 1365, height: 900 })
    for (const [n, name] of [
      ['任务库', 'library'],
      ['运行记录', 'history'],
      ['结果对比', 'compare'],
    ]) {
      await page.getByRole('button', { name: n, exact: true }).click()
      if (name === 'compare') await page.locator('.split-comparison').waitFor({ timeout: 20000 })
      await shot(name)
    }
    await page.goto(base + '/#run=lab-text-288-s42&n=288')
    await page.locator('.camera video').waitFor()
    await shot('replay')
    await page.getByRole('tab', { name: /任务图/ }).click()
    await shot('tasks')
    await page.getByRole('tab', { name: /时间线/ }).click()
    await shot('events')
  }
} finally {
  await browser.close()
}

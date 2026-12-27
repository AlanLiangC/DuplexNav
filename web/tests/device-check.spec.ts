import { expect, test } from '@playwright/test'
import path from 'node:path'
import fs from 'node:fs'
import { button, listen, login, shot } from './support'
import { device } from './device'

test('permission denial is actionable and keeps text controls available', async ({ page }) => {
  const errors = listen(page)
  await page.addInitScript(() => {
    Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {
      value: async () => {
        throw new DOMException('denied', 'NotAllowedError')
      },
    })
  })
  await login(page)
  await button(page, '查看服务状态').click()
  await button(page, '本机试音').click()
  await expect(page.getByRole('region', { name: '本机音频测试' })).toContainText('地址栏授权')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('textbox', { name: '导航指令' })).toBeVisible()
  expect(errors).toEqual([])
})

test('local test releases the mic on silence and dismissal without sending audio', async ({ page }) => {
  const errors = listen(page)
  await device(page)
  await page.addInitScript(() => {
    const stop = MediaStreamTrack.prototype.stop
    MediaStreamTrack.prototype.stop = function () {
      document.body.dataset.releases = String(Number(document.body.dataset.releases || 0) + 1)
      stop.call(this)
    }
  })
  await page.setViewportSize({ width: 375, height: 800 })
  await login(page)
  await button(page, '查看服务状态').click()
  await button(page, '本机试音').click()
  await expect(page.locator('.device-check')).toContainText('没有检测到明显声音', { timeout: 8000 })
  await expect(page.locator('body')).toHaveAttribute('data-releases', '1')
  await button(page, '重新试音').click()
  await expect(page.locator('.device-check')).toContainText('说一句话')
  await expect(page.locator('.device-check')).toBeInViewport()
  await page.keyboard.press('Escape')
  await expect(page.locator('body')).toHaveAttribute('data-releases', '2')
  expect(await page.evaluate(() => window.testMic.sent)).toBe(0)
  expect(errors).toEqual([])
})

test('local test uses the production capture path and plays 38 packets without a live socket', async ({
  page,
}) => {
  const location = path.join(process.env.SPEECH_DIR || '../artifacts/verification/speech', 'where.wav')
  test.skip(!fs.existsSync(location), 'Requires a generated speech sample')
  const errors = listen(page)
  await device(page)
  await login(page)
  const external: string[] = []
  page.on('websocket', (ws) => {
    if (ws.url().endsWith('/audio')) external.push(ws.url())
  })
  page.on('request', (r) => {
    if (['POST', 'PUT', 'PATCH'].includes(r.method())) external.push(r.url())
  })
  await button(page, '查看服务状态').click()
  await button(page, '本机试音').click()
  await expect(page.locator('.device-check')).toContainText('说一句话')
  await page.evaluate((data) => window.testMic.play(data), fs.readFileSync(location).toString('base64'))
  await expect(page.locator('.device-check')).toContainText('回放中', { timeout: 8000 })
  await shot(page, 'device-check')
  await expect(page.locator('.device-check')).toContainText('已完成回放', { timeout: 8000 })
  expect(await page.evaluate(() => window.testMic.outputs)).toBe(38 * 1280)
  expect(await page.evaluate(() => window.testMic.sent)).toBe(0)
  expect(external).toEqual([])
  expect(errors).toEqual([])
})

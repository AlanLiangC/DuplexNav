import { expect, test } from '@playwright/test'
import { button, listen, login, shot } from './support'

test('Go2 standby, onboarding, responsive layout and archive session', async ({ page }) => {
  test.setTimeout(75000)
  const errors = listen(page)
  await login(page, '#page=go2')
  const status = async () => (await page.request.get('/v1/go2')).json()
  test.skip(!!(await status()).id, 'Do not interact with an existing connection')
  await expect(button(page, '配对 Orin')).toBeEnabled()
  await expect(page.getByText('检测服务', { exact: true })).toHaveCount(0)
  await page.evaluate(() => document.fonts.ready)
  await shot(page, 'go2-console')
  for (const width of [390, 320, 768, 900, 1024, 1280]) {
    await page.setViewportSize({ width, height: 850 })
    if (width === 390) await shot(page, 'go2-mobile')
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
      String(width),
    ).toBeLessThanOrEqual(width)
  }
  await page.setViewportSize({ width: 1440, height: 900 })
  await button(page, '接入指南').click()
  await expect(page.getByText('bash scripts/go2.sh clone root@localhost:2223')).toBeVisible()
  await expect(
    page.getByText('bash deploy/go2/mac.sh setup && bash deploy/go2/mac.sh doctor'),
  ).toBeVisible()
  await expect(page.getByText('bash deploy/go2/mac.sh drive', { exact: true })).toBeVisible()
  await expect(page.getByText(/无需填写 safety.json/)).toBeVisible()
  await expect(page.locator('.g2-version')).toContainText((await status()).commit)
  await page.keyboard.press('Escape')
  await button(page, '放大画面').click()
  await expect(button(page, '退出全屏')).toBeVisible()
  await page.keyboard.press('Escape')
  await button(page, '行走轨迹').click()
  await expect(page.getByText('轨迹采样')).toBeVisible()
  await button(page, '近场雷达').click()
  expect(errors).toEqual([])
  if (!process.env.DUPLEX_GO2_DEMO || !(await status()).demo) return
  await button(page, '配对 Orin').click()
  await expect(button(page, '复制配对码')).toBeVisible()
  await page.keyboard.press('Escape')
  await button(page, '存档演练').click()
  const frame = page.getByAltText('ABotN 前视存档帧')
  await expect(frame).toBeVisible()
  await page.getByLabel('视觉复核').check()
  const input = page.getByRole('textbox', { name: 'Go2 导航指令' })
  await input.fill('Go forward along the road for ten meters.')
  await button(page, '开始推理').click()
  await expect.poll(async () => (await status()).policy?.prediction?.points.length).toBe(10)
  await expect(page.locator('.g2-scope-data strong').filter({ hasText: '10' })).toBeVisible()
  await page.setViewportSize({ width: 390, height: 844 })
  await shot(page, 'go2-stream-mobile')
  await page.setViewportSize({ width: 1440, height: 900 })
  await shot(page, 'go2-stream')
  await button(page, '暂停').click()
  await expect(button(page, '恢复')).toBeEnabled()
  const held = (await status()).policy.decisions
  await input.fill('前面的画面中能看到什么？')
  await button(page, '发送').click()
  await expect
    .poll(
      async () => (await status()).policy?.dialogue?.some((d: { cause: string }) => d.cause === 'vision'),
      { timeout: 18000 },
    )
    .toBe(true)
  expect((await status()).policy.decisions).toBe(held)
  await shot(page, 'go2-pause')
  await button(page, '恢复').click()
  await expect.poll(async () => (await status()).policy?.prediction?.points.length).toBe(10)
  await button(page, '结束').click()
  await expect(button(page, '开始推理')).toBeVisible()
  await button(page, '断开演练').click()
  await button(page, '确认断开设备').click()
  await expect(button(page, '配对 Orin')).toBeEnabled()
  expect(errors).toEqual([])
})

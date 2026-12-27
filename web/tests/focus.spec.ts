import { test, expect } from '@playwright/test'
import path from 'node:path'
import { button, launch, listen, login, log, out, status } from './support'

test('full screen and narrow-screen controls share the current action boundary', async ({ page }) => {
  test.skip(process.env.DUPLEX_FOCUS !== '1', 'Requires a live lab')
  test.setTimeout(18 * 60 * 1000)
  const problems = listen(page)
  const prior = process.env.FOCUS_REJOIN
  if (prior) {
    await login(page, '#run=' + prior + '&n=288')
    await button(page, '接管控制').click()
  } else await launch(page, 288)
  await expect
    .poll(async () => (await status(page)).state?.submitted ?? 0, {
      timeout: 160000,
    })
    .toBeGreaterThan(0)
  const initial = (await status(page)).state!
  await button(page, '全屏查看').click()
  if (!prior) await button(page, '全屏暂停').click()
  await expect(button(page, '全屏继续导航')).toBeEnabled({ timeout: 25000 })
  await expect(page.getByRole('group', { name: '全屏控制' })).toContainText('已暂停')
  expect((await status(page)).state?.state).toBe('HELD')
  await page.screenshot({ path: path.join(out, 'focus-held.png') })
  await button(page, '退出全屏').click()
  await expect(page.locator('.in-view')).toHaveCount(0)
  await page.setViewportSize({ width: 320, height: 600 })
  await button(page, '全屏查看').click()
  await expect(button(page, '全屏继续导航')).toBeInViewport({ ratio: 1 })
  await page.screenshot({ path: path.join(out, 'focus-320.png'), animations: 'disabled' })
  await button(page, '退出全屏').click()
  await expect(page.locator('.in-view')).toHaveCount(0)
  await page.setViewportSize({ width: 375, height: 490 })
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight))
  await expect(button(page, '快捷继续导航')).toBeInViewport({ ratio: 1 })
  await page.screenshot({ path: path.join(out, 'focus-quick.png'), animations: 'disabled' })
  await button(page, '快捷继续导航').click()
  await expect
    .poll(async () => (await status(page)).state?.submitted ?? 0, {
      timeout: 40000,
    })
    .toBeGreaterThan(initial.submitted)
  await button(page, '回到导航画面').click()
  await expect(button(page, '快捷暂停')).toHaveCount(0)
  const resumed = (await status(page)).state!
  expect(resumed.session_id).toBe(initial.session_id)
  expect(resumed.home_anchor).toBe(initial.home_anchor)
  await expect
    .poll(async () => (await status(page)).run.status, {
      timeout: 15 * 60 * 1000,
      intervals: [1000, 2000, 5000],
    })
    .toBe('completed')
  const events = await log(page)
  expect(events.filter((e) => e.kind === 'command.accepted').map((e) => e.payload.intent)).toEqual([
    'hold',
    'resume',
  ])
  expect(events.filter((e) => e.kind === 'motion.held')).toHaveLength(1)
  expect((await status(page)).summary?.replay_match).toBe(true)
  expect(problems).toEqual([])
})

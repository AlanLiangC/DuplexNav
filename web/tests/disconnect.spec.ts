import { test, expect } from '@playwright/test'
import { button, launch, listen, log, login, shot, status, text } from './support'

declare global {
  interface Window {
    eventSockets: WebSocket[]
  }
}

test('recover a dropped socket, lose the controller and reclaim from an independent browser', async ({
  page,
  browser,
}) => {
  test.skip(process.env.DUPLEX_DISCONNECT !== '1', 'Requires an exclusive live GPU lab session')
  test.setTimeout(20 * 60 * 1000)
  const issues = listen(page)
  await page.addInitScript(() => {
    Object.defineProperty(window, 'RTCPeerConnection', { value: undefined })
    window.eventSockets = []
    const Native = window.WebSocket
    window.WebSocket = class extends Native {
      constructor(url: string | URL, protocols?: string | string[]) {
        super(url, protocols)
        if (this.url.endsWith('/events')) window.eventSockets.push(this)
      }
    }
  })
  await launch(page, 288)
  await expect(page.locator('.media-badge.glass')).toHaveText('JPEG', { timeout: 145000 })
  await expect
    .poll(async () => (await status(page)).state?.submitted ?? 0, { timeout: 25000 })
    .toBeGreaterThan(0)
  const first = await status(page)
  await shot(page, 'jpeg')
  await page.evaluate(() => window.eventSockets[0].close())
  await expect.poll(() => page.evaluate(() => window.eventSockets.length)).toEqual(2)
  await expect(button(page, '暂停')).toBeEnabled()
  await text(page, '现在要去哪儿？')
  expect((await status(page)).state?.session_id).toBe(first.state!.session_id)
  const separate = await browser.newContext({ viewport: { width: 390, height: 844 }, locale: 'zh-CN' })
  const mobile = await separate.newPage()
  const warnings = listen(mobile)
  await login(mobile, new URL(page.url()).hash)
  await expect(mobile.getByText('只读', { exact: true })).toBeVisible()
  await expect(button(mobile, '暂停')).toHaveCount(0)
  await page.close()
  await expect(button(mobile, '接管控制')).toBeEnabled({ timeout: 22000 })
  await expect.poll(async () => (await status(mobile)).state?.state, { timeout: 23000 }).toBe('HELD')
  const held = (await status(mobile)).state!
  expect(held.in_flight).toBeNull()
  expect(held.dialogue.some((e) => e.source === 'lease')).toBeTruthy()
  await shot(mobile, 'reclaim')
  await button(mobile, '接管控制').click()
  await expect(button(mobile, '继续导航')).toBeEnabled()
  await shot(mobile, 'mobile-held')
  await button(mobile, '继续导航').click()
  await expect
    .poll(async () => (await status(mobile)).state?.submitted ?? 0, { timeout: 30000 })
    .toBeGreaterThan(held.submitted)
  const resumed = (await status(mobile)).state!
  expect(resumed.session_id).toBe(first.state!.session_id)
  expect(resumed.home_anchor).toEqual(first.state!.home_anchor)
  await shot(mobile, 'mobile-live')
  await expect
    .poll(async () => (await status(mobile)).run.status, {
      timeout: 16 * 60 * 1000,
      intervals: [1200, 2500, 4500],
    })
    .toBe('completed')
  const snap = await status(mobile)
  console.log(
    'Lease recovery',
    snap.run.run_id,
    snap.summary?.reason,
    snap.summary?.earned,
    '/',
    snap.summary?.possible,
  )
  const events = await log(mobile)
  expect(events.filter((e) => e.kind === 'command.accepted').map((e) => e.payload.intent)).toEqual([
    'query',
    'hold',
    'resume',
  ])
  expect(events.filter((e) => e.kind === 'motion.held')).toHaveLength(1)
  expect(events.map((e) => e.seq)).toEqual(Array.from({ length: events.length }, (_, i) => i + 1))
  expect(issues.concat(warnings)).toEqual([])
  await shot(mobile, 'mobile-finish')
  await separate.close()
})

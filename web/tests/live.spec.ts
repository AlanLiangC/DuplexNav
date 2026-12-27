import { test, expect } from '@playwright/test'
import { button, launch, listen, log, shot, status, text } from './support'
import type { Page } from '@playwright/test'
import type { Snapshot } from '../src/model'

test.describe('GPU acceptance', () => {
  test.skip(process.env.DUPLEX_LIVE !== '1', 'Enable with DUPLEX_LIVE=1 on a provisioned host')
  test.setTimeout(22 * 60 * 1000)
  async function watch(page: Page, n: number) {
    await expect
      .poll(async () => (await status(page)).state?.decision || 0, {
        timeout: 155000,
        intervals: [500, 1000, 1200],
      })
      .toBeGreaterThan(0)
    await expect(page.locator('.media-badge.glass')).toHaveText(/WebRTC|JPEG/, { timeout: 12000 })
    console.log('Transport', await page.locator('.media-badge.glass').textContent())
    await shot(page, 'live-' + n)
  }
  async function finish(page: Page, n: number) {
    let snap: Snapshot
    await expect
      .poll(
        async () => {
          snap = await status(page)
          return snap.run.status
        },
        { timeout: 18 * 60 * 1000, intervals: [1200, 2500, 4000, 5000] },
      )
      .toMatch(/completed|failed|aborted|partial|ended/)
    snap = await status(page)
    console.log(
      'Result',
      snap.run.run_id,
      snap.summary?.reason,
      'score',
      snap.summary?.earned,
      '/',
      snap.summary?.possible,
    )
    await expect(page.locator('.action-bar .result-badge')).toBeVisible({ timeout: 12000 })
    await shot(page, 'result-' + n)
    expect(snap.summary?.status).toBe('completed')
    expect(snap.summary?.replay_match).toBe(true)
    await expect(page.locator('.camera video')).toBeVisible({ timeout: 11000 })
    await button(page, '下载本局产物').click()
    const link = page.getByRole('link', { name: '下载 playback.mp4' })
    await expect(link).toHaveCount(1)
    const [download] = await Promise.all([page.waitForEvent('download'), link.click()])
    expect(download.suggestedFilename()).toBe('playback.mp4')
    expect(await download.failure()).toBeNull()
    await button(page, '关闭').click()
    const events = await log(page)
    const actions = events.filter((e) => e.kind === 'action.submitted')
    expect(actions.length).toBeGreaterThan(0)
    expect(events.map((e) => e.seq)).toEqual(Array.from({ length: events.length }, (_, i) => i + 1))
    await page.getByRole('tab', { name: '时间线' }).click()
    const mark = page.locator('.event-time:enabled').first()
    await mark.click()
    expect(
      await page.locator('.camera video').evaluate((v: HTMLVideoElement) => v.currentTime),
    ).toBeGreaterThan(0)
    return { snap, events }
  }
  test('001 native benchmark preview, motion and export', async ({ page }) => {
    const errors = listen(page)
    await launch(page, 1, '基准评测')
    await watch(page, 1)
    await expect(button(page, '暂停')).toHaveCount(0)
    await button(page, '英文原文').click()
    await expect(page.locator('.episode-info h1')).toContainText('bedspread')
    const { snap, events } = await finish(page, 1)
    expect(snap.run.profile).toEqual('lightnav')
    expect(events.some((e) => e.kind === 'command.accepted')).toBe(false)
    expect(errors).toEqual([])
  })
  for (const n of [235, 288, 341, 365, 370]) {
    test(`${n} interactive, real renderer and policy`, async ({ page, context }) => {
      const errors = listen(page)
      await launch(page, n)
      await watch(page, n)
      const before = (await status(page)).state!
      if (n === 235) {
        await text(page, '现在要去哪儿？')
        await text(page, '完成后回到起点')
        await expect.poll(async () => (await status(page)).state?.tasks.length).toBe(2)
        const after = (await status(page)).state!
        expect(after.goal_version).toEqual(before.goal_version)
        expect(after.tasks[1].state).toBe('queued')
        await page.getByRole('tab', { name: /任务图/ }).click()
        await shot(page, 'append-235')
      }
      if (n === 288) {
        const second = await context.newPage()
        await second.goto(page.url())
        await expect(second.getByText('只读', { exact: true })).toBeVisible()
        await expect(button(second, '暂停')).toHaveCount(0)
        await text(page, '等一下')
        await expect(button(page, '继续导航')).toBeEnabled({ timeout: 16000 })
        await expect(page.locator('.countdown')).toBeVisible()
        await shot(page, 'hold-288')
        const at = (await status(page)).state!
        expect(at.state).toBe('HELD')
        expect(at.in_flight).toBeNull()
        await button(page, '继续导航').click()
        await expect
          .poll(async () => (await status(page)).state?.submitted ?? 0, { timeout: 30000 })
          .toBeGreaterThan(at.submitted)
        expect((await status(page)).state?.session_id).toBe(at.session_id)
        await second.close()
      }
      if (n === 341) {
        await text(page, '你还记得我们从哪儿出发吗？')
        await page.locator('.line .evidence').first().click()
        await expect(page.locator('.frame-shot')).toBeVisible()
        await button(page, '关闭').click()
        await text(page, '顺便留意一下门边的开关')
        await text(page, '等一下，先回门口')
        await expect.poll(async () => (await status(page)).state?.tasks[0].state).toBe('suspended')
        const detour = (await status(page)).state!
        await expect
          .poll(async () => (await status(page)).state?.submitted ?? 0, { timeout: 30000 })
          .toBeGreaterThan(detour.submitted)
        await text(page, '继续刚才的任务')
        await expect.poll(async () => (await status(page)).state?.active_id).toEqual(before.active_id)
        expect((await status(page)).state?.home_anchor).toEqual(before.home_anchor)
        await shot(page, 'resumed-341')
      }
      if (n === 365) {
        await text(page, '能看到用来站着湿擦地板的工具吗？请根据画面回答。')
        await expect(page.locator('.line.assistant').first()).toBeVisible({ timeout: 23000 })
        await shot(page, 'evidence-365')
      }
      if (n === 370) {
        await text(page, '顺便留意一下白色拱形床头板')
        await text(page, '顺便留意一下白色拱形床头板')
        expect(Object.keys((await status(page)).state?.monitors || {})).toHaveLength(1)
        await page.getByRole('tab', { name: /任务图/ }).click()
        await shot(page, 'monitor-370')
      }
      const { events } = await finish(page, n)
      expect(events.some((e) => e.kind === 'command.accepted')).toBe(true)
      expect(errors).toEqual([])
    })
  }
})

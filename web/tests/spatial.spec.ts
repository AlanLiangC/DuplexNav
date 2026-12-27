import { expect, test } from '@playwright/test'
import { button, listen, log, login, shot, status, text } from './support'

test('235 recalls the first image while moving, then replays the estimated route', async ({ page }) => {
  test.skip(process.env.DUPLEX_SPATIAL !== '1', 'Needs a local renderer, models and depth service')
  test.setTimeout(22 * 60 * 1000)
  const errors = listen(page)
  await login(page, '#n=235')
  await button(page, '交互实验').click()
  await button(page, '导航策略').click()
  await page.getByRole('option', { name: /DuplexNav · 空间/ }).click()
  await page.getByRole('button', { name: /开始导航/ }).click()
  await expect(page).toHaveURL(/run=/)
  await expect
    .poll(async () => (await status(page)).state?.submitted || 0, {
      timeout: 180000,
      intervals: [500, 1200],
    })
    .toBeGreaterThanOrEqual(3)
  const run = await status(page)
  console.log('Started', run.run.run_id, run.run.profile)
  expect(run.run.profile).toBe('duplex_spatial')
  await expect
    .poll(async () => (await status(page)).state?.step_id ?? 0, { timeout: 30000 })
    .toBeGreaterThan(0)
  const before = (await status(page)).state!
  await text(page, '起点和现在的视野有什么区别？')
  const evidence = page
    .locator('.line.assistant')
    .filter({ has: page.locator('.evidence') })
    .last()
    .locator('.evidence')
  await expect(evidence).toHaveCount(2, { timeout: 45000 })
  const reply = (await status(page)).state!.dialogue.find((d) => d.cause === 'vision')
  expect(reply?.evidence_ids?.[0]).toBe(before.home_anchor)
  expect(reply?.evidence_ids?.[1]).not.toBe(before.home_anchor)
  await shot(page, 'spatial-answer')
  for (const buttonIndex of [0, 1]) {
    await evidence.nth(buttonIndex).click()
    await expect(page.locator('.frame-shot')).toBeVisible()
    await button(page, '关闭').click()
  }
  await expect
    .poll(async () => (await status(page)).state?.submitted || 0, { timeout: 45000 })
    .toBeGreaterThan(before.submitted)
  const after = (await status(page)).state!
  expect(after.active_id).toBe(before.active_id)
  expect(after.home_anchor).toBe(before.home_anchor)
  await page.getByRole('tab', { name: /任务图/ }).click()
  const slider = page.getByRole('slider', { name: '选择路线观测帧' })
  await expect(slider).toBeEnabled()
  await slider.press('Home')
  await expect(slider).toHaveAttribute('aria-valuetext', '帧 0')
  await page.locator('.trace').scrollIntoViewIfNeeded()
  await shot(page, 'spatial-trace')
  await button(page, '最新').click()
  await expect
    .poll(async () => (await status(page)).run.status, {
      timeout: 18 * 60 * 1000,
      intervals: [1800, 3200, 5000],
    })
    .toMatch(/completed|failed|aborted|partial|ended/)
  const final = await status(page)
  console.log(
    'Result',
    final.run.run_id,
    final.summary?.reason,
    'score',
    final.summary?.earned,
    '/',
    final.summary?.possible,
  )
  expect(final.summary?.status).toBe('completed')
  expect(final.summary?.replay_match).toBe(true)
  const events = await log(page)
  const selection = events.find((e) => e.kind === 'vision.selection')!
  const answer = events.find((e) => e.kind === 'vision.result' && e.payload.tool === 'query')!
  expect(answer.goal_version).toBe(selection.goal_version)
  expect(selection.payload.source).toBe('home')
  expect(answer.payload.stale).toBe(false)
  expect(answer.payload.evidence_frame_ids).toEqual(selection.payload.evidence_frame_ids)
  expect(events.some((e) => e.kind === 'motion.held')).toBe(false)
  expect(events.filter((e) => e.kind === 'geometry.estimate').length).toBeGreaterThan(1)
  await page.getByRole('tab', { name: /任务图/ }).click()
  await slider.press('Home')
  await slider.press('ArrowRight')
  await button(page, '定位录像').click()
  await expect
    .poll(async () =>
      page.locator('.camera video').evaluate((video: HTMLVideoElement) => video.currentTime),
    )
    .toBeGreaterThan(0)
  await shot(page, 'spatial-replay')
  expect(errors).toEqual([])
})

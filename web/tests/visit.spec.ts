import { expect, test } from '@playwright/test'
import { button, listen, log, login, shot, status, text } from './support'

test('a cited observation can be explicitly visited and the earlier plan resumed', async ({ page }) => {
  test.skip(process.env.DUPLEX_VISIT !== '1', 'Requires vision, navigation, G1+ and a free lab')
  test.setTimeout(19 * 60 * 1000)
  const problems = listen(page)
  await login(page, '#n=288')
  const goal = process.env.VISIT_SUBJECT ?? '门边的开关'
  const field = page.getByRole('textbox', { name: '导航指令', exact: true })
  await field.fill('顺便留意一下' + goal)
  await field.press('Enter')
  await expect(page.locator('.opening-plan')).toContainText('沿途观察')
  await button(page, '确认并出发').click()
  await expect(page).toHaveURL(/run=/)
  console.log('Started', page.url().split('#')[1])
  await expect
    .poll(async () => (await status(page)).state?.submitted ?? 0, { timeout: 180000 })
    .toBeGreaterThan(0)
  const before = (await status(page)).state!
  const revisit = button(page, '过去看看')
  await expect(revisit).toBeVisible({ timeout: 70000 })
  await expect(page.locator('.messages .evidence')).toHaveCount(2)
  await shot(page, 'visit-evidence')
  const watch = Object.values((await status(page)).state!.monitors).find(
    (w) => w.reported && w.subject === goal,
  )!
  expect(watch).toBeTruthy()
  const old = (await status(page)).state!
  expect(old.session_id).toBe(before.session_id)
  if (process.env.VISIT_TYPED === '1') await text(page, '过去看看')
  else await revisit.click()
  await expect(page.locator('.messages')).toContainText('已保存进度', { timeout: 10000 })
  await expect(revisit).toHaveCount(0)
  const switched = (await status(page)).state!
  expect(switched.goal_version).toBeGreaterThan(before.goal_version)
  expect(switched.home_anchor).toBe(before.home_anchor)
  expect(switched.tasks.some((t) => t.id === before.active_id && t.state === 'suspended')).toBe(true)
  expect(switched.tasks.some((t) => t.id === switched.active_id && t.instruction.includes(goal))).toBe(true)
  await shot(page, 'visit-accepted')
  await expect
    .poll(
      async () => {
        const s = (await status(page)).state!
        return s.active_id === before.active_id || s.submitted > switched.submitted
      },
      { timeout: 55000 },
    )
    .toBeTruthy()
  if (!process.env.VISIT_AUTO && (await status(page)).state!.active_id !== before.active_id)
    await text(page, '恢复原任务')
  await expect
    .poll(async () => (await status(page)).state?.active_id, {
      timeout: 600000,
      intervals: [300, 500, 1000],
    })
    .toBe(before.active_id)
  const after = (await status(page)).state!
  expect(after.home_anchor).toBe(before.home_anchor)
  const check = after.tasks.find((t) => t.report_id === watch.id)
  if (process.env.VISIT_AUTO) {
    expect(['matched', 'visible', 'unconfirmed']).toContain(check?.review)
    if (check?.review === 'matched') {
      expect(check.review_distance_m).toBeGreaterThan(0)
      expect(check.review_distance_m).toBeLessThanOrEqual(1.1)
      expect(check.evidence).toEqual([check.review_anchor])
      expect(check.state).toBe('completed')
    } else {
      expect(check?.state).toBe('cancelled')
    }
  }
  await page.getByRole('tab', { name: /任务图/ }).click()
  await shot(page, 'visit-resume')
  await expect
    .poll(async () => (await status(page)).run.status, {
      timeout: 12 * 60 * 1000,
      intervals: [1000, 2000, 4000],
    })
    .toBe('completed')
  const events = await log(page)
  expect(events.filter((e) => e.kind === 'monitor.reported')).toHaveLength(1)
  const resolutions = events.filter((e) => e.kind === 'reference.resolved')
  expect(resolutions).toHaveLength(1)
  expect(resolutions[0].payload.evidence_ids).toEqual(watch.observations)
  expect(events.filter((e) => e.kind === 'task.resumed')).toHaveLength(1)
  const snap = await status(page)
  expect(snap.summary?.replay_match).toBe(true)
  console.log({
    id: snap.run.run_id,
    steps: watch.observations.map((x) => x.split(':').at(-1)),
    recheck: events.filter((e) => e.payload.tool === 'revisit').map((e) => e.payload.matched),
    result: check?.review,
    distance: check?.review_distance_m,
    sdk: snap.summary?.earned,
    possible: snap.summary?.possible,
  })
  if (process.env.VISIT_EXPECT) expect(check?.review).toBe(process.env.VISIT_EXPECT)
  expect(problems).toEqual([])
})

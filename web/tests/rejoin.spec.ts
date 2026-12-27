import { test, expect } from '@playwright/test'
import { login, button, status, log, shot } from './support'

test('recover a second controller loss while verifying a stop', async ({ page }) => {
  const run = process.env.DUPLEX_REJOIN
  test.skip(!run, 'Requires an interrupted lab run left in HELD by a second lease expiration')
  test.setTimeout(15 * 60 * 1000)
  await login(page, `#run=${run}&n=288`)
  await expect(button(page, '接管控制')).toBeEnabled({ timeout: 18000 })
  await button(page, '接管控制').click()
  const held = await status(page)
  expect(held.state?.state).toBe('HELD')
  await button(page, '继续导航').click()
  await expect
    .poll(async () => (await status(page)).run.status, { timeout: 12 * 60 * 1000, intervals: [1200, 3000] })
    .toBe('completed')
  const snap = await status(page)
  console.log(
    'Rejoin',
    snap.run.run_id,
    snap.summary?.reason,
    snap.summary?.earned,
    '/',
    snap.summary?.possible,
  )
  const events = await log(page)
  if (held.run.opening?.kind === 'hold') {
    expect(held.state?.submitted).toBe(0)
    expect(events.filter((e) => e.kind === 'motion.held')).toHaveLength(1)
    expect(events.filter((e) => e.kind === 'action.submitted').length).toBeGreaterThan(0)
  } else {
    expect(events.filter((e) => e.kind === 'motion.held')).toHaveLength(2)
    expect(events.filter((e) => e.kind === 'action.discarded').length).toBeGreaterThan(0)
  }
  expect(snap.state?.home_anchor).toBe(held.state?.home_anchor)
  await shot(page, 'rejoin-finish')
})

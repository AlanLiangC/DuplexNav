import { expect, test } from '@playwright/test'
import path from 'node:path'
import { button, listen, log, login, out, status } from './support'

test('hold at reset, ask in fullscreen, preserve draft and resume from the first frame', async ({
  page,
}) => {
  test.skip(process.env.DUPLEX_TYPING !== '1', 'Requires G1+')
  test.setTimeout(18 * 60 * 1000)
  const problems = listen(page)
  await login(page, '#n=288')
  const compose = page.getByRole('textbox', { name: '导航指令', exact: true })
  await compose.fill('等一下')
  await compose.press('Enter')
  await expect(button(page, '载入并暂停')).toBeEnabled()
  await button(page, '载入并暂停').click()
  await expect(page).toHaveURL(/run=/)
  const id = new URLSearchParams(new URL(page.url()).hash.slice(1)).get('run')
  console.log('Started text trial', id)
  await expect.poll(async () => (await status(page)).state?.state, { timeout: 170000 }).toBe('HELD')
  const frozen = (await status(page)).state!
  expect(frozen.submitted).toBe(0)
  expect(frozen.decision_step).toBe(0)
  const ask = '记得我们从哪儿出发吗？'
  await compose.fill(ask)
  await page.setViewportSize({ width: 320, height: 600 })
  await button(page, '全屏查看').click()
  await button(page, '全屏文字输入').click()
  const field = page.getByRole('textbox', { name: '全屏导航指令' })
  await expect(field).toHaveValue(ask)
  await expect(button(page, '全屏继续导航')).toBeInViewport({ ratio: 1 })
  await expect(button(page, '全屏发送指令')).toBeInViewport({ ratio: 1 })
  await field.press('Enter')
  await expect(page.locator('.quick-line')).toContainText('起点')
  expect((await status(page)).state?.state).toBe('HELD')
  await page.screenshot({ path: path.join(out, 'fullscreen-text-mobile.png'), animations: 'disabled' })
  await field.fill('顺便留意门边的开关')
  await button(page, '退出全屏').click()
  await expect(compose).toHaveValue('顺便留意门边的开关')
  await page.setViewportSize({ width: 1380, height: 880 })
  await button(page, '全屏查看').click()
  await page.keyboard.press('/')
  await expect(field).toHaveValue('顺便留意门边的开关')
  await field.press('Enter')
  await expect(page.locator('.quick-line')).toContainText('有图像证据再汇报')
  expect((await status(page)).state?.goal_version).toBe(frozen.goal_version)
  expect((await status(page)).state?.submitted).toBe(0)
  await field.fill('继续刚才的任务')
  await page.screenshot({ path: path.join(out, 'fullscreen-text.png'), animations: 'disabled' })
  await field.press('Enter')
  await expect
    .poll(async () => (await status(page)).state?.submitted ?? 0, { timeout: 60000 })
    .toBeGreaterThan(0)
  const now = (await status(page)).state!
  expect(now.session_id).toBe(frozen.session_id)
  expect(now.home_anchor).toBe(frozen.home_anchor)
  await button(page, '退出全屏').click()
  await expect
    .poll(async () => (await status(page)).run.status, {
      timeout: 15 * 60 * 1000,
      intervals: [1000, 2000, 4000],
    })
    .toBe('completed')
  const events = await log(page)
  const intents = events.filter((e) => e.kind === 'command.accepted')
  expect(intents.map((e) => e.payload.intent)).toEqual(['hold', 'query', 'monitor', 'resume'])
  expect(events.filter((e) => e.kind === 'motion.held')).toHaveLength(1)
  expect(events.find((e) => e.kind === 'nav.inference')!.seq).toBeGreaterThan(intents[3].seq)
  const snap = await status(page)
  console.log({
    intents: intents.map((e) => e.payload.intent),
    sdk: snap.summary?.earned,
    possible: snap.summary?.possible,
  })
  expect(snap.summary?.replay_match).toBe(true)
  expect(problems).toEqual([])
})

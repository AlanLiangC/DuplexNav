import { expect, test } from '@playwright/test'
import { button, listen, log, login, shot, status } from './support'
import type { Page } from '@playwright/test'

const editor = (page: Page) => page.getByRole('textbox', { name: '导航指令' })
const modal = (page: Page) => page.getByRole('dialog', { name: '确认出发指令' })

test('preview is reversible and isolated from benchmark mode', async ({ page }) => {
  const errors = listen(page)
  const posts: string[] = []
  page.on('request', (r) => {
    if (r.method() === 'POST' && r.url().endsWith('/v1/runs')) posts.push(r.url())
  })
  await login(page, '#n=235')
  const phrase = '去电视机旁边，然后回到起点'
  await editor(page).fill(phrase)
  await page.getByRole('tab', { name: '任务图' }).click()
  await page.getByRole('tab', { name: '对话' }).click()
  await expect(editor(page)).toHaveValue(phrase)
  await editor(page).press('Enter')
  await expect(modal(page)).toBeVisible()
  await expect(modal(page).getByRole('listitem')).toHaveText(['去电视机旁边', '回到起点'])
  await shot(page, 'opening')
  await modal(page).getByRole('button', { name: '提问' }).click()
  await expect(modal(page).locator('section')).toContainText('继续执行原任务')
  await page.keyboard.press('Escape')
  await expect(editor(page)).toHaveValue(phrase)
  await page.setViewportSize({ width: 340, height: 640 })
  await button(page, '预览出发指令').click()
  await expect(modal(page).getByRole('listitem')).toHaveCount(2)
  await expect(button(page, '确认并出发')).toBeInViewport({ ratio: 1 })
  expect(await modal(page).evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  await shot(page, 'opening-mobile')
  await button(page, '返回编辑').click()
  await editor(page).fill('结束本局')
  await editor(page).press('Enter')
  await expect(modal(page)).toContainText('当前没有运行中的实验')
  await expect(button(page, '确认并出发')).toBeDisabled()
  await button(page, '返回编辑').click()
  await editor(page).fill('等一下')
  await editor(page).press('Enter')
  await expect(modal(page)).toContainText('停留在出发点')
  await expect(button(page, '载入并暂停')).toBeVisible()
  await button(page, '返回编辑').click()
  await button(page, '基准评测').click()
  await expect(editor(page)).toHaveCount(0)
  await expect(button(page, '预览出发指令')).toHaveCount(0)
  expect(posts).toEqual([])
  expect(errors).toEqual([])
})
test('G1+ first frame resolves the replacement before any inference or motion', async ({ page }) => {
  test.skip(process.env.DUPLEX_OPENING !== '1', 'Requires the lab')
  test.setTimeout(18 * 60 * 1000)
  const errors = listen(page)
  await login(page, '#n=235')
  await editor(page).fill('改去电视机旁边')
  await page.getByRole('button', { name: /预览指令/ }).click()
  await expect(modal(page).locator('section')).toContainText('更改目标')
  await expect(modal(page).locator('strong')).toHaveText('电视机旁边')
  await expect(button(page, '确认并出发')).toBeEnabled()
  await button(page, '确认并出发').click()
  await expect(page).toHaveURL(/run=/)
  const id = new URLSearchParams(new URL(page.url()).hash.slice(1)).get('run')
  console.log('Started', id)
  await expect(page.locator('h1')).toContainText('自定目标电视机旁边')
  await expect(page.locator('.messages')).toContainText('已更新目标', { timeout: 180000 })
  await shot(page, 'opening-live')
  await expect
    .poll(async () => (await status(page)).run.status, {
      timeout: 14 * 60 * 1000,
      intervals: [1000, 2000, 4000],
    })
    .toBe('completed')
  const events = await log(page)
  const command = events.findIndex((e) => e.kind === 'command.accepted')
  expect(command).toBeGreaterThan(events.findIndex((e) => e.kind === 'observation.decision'))
  expect(events[command].payload.intent).toBe('replace')
  expect(events[command].step_id).toBe(0)
  const connected = events.findIndex((e) => e.kind === 'nav.connected')
  expect(connected).toBeGreaterThan(command)
  expect(events[connected].payload.instruction).not.toMatch(/for some television time/i)
  expect(events.filter((e) => e.kind === 'command.accepted')).toHaveLength(1)
  const actions = events.filter((e) => e.kind === 'action.submitted')
  expect(actions.length).toBeGreaterThan(0)
  expect(actions.every((e) => e.goal_version === events[command].goal_version)).toBeTruthy()
  const snap = await status(page)
  expect(snap.summary?.replay_match).toBe(true)
  console.log({
    id,
    command,
    connected,
    motion: actions.length,
    sdk: snap.summary?.earned,
    possible: snap.summary?.possible,
  })
  await page.reload()
  await expect(page.locator('h1')).toContainText('自定目标电视机旁边')
  await page.locator('.opening-original summary').click()
  await expect(page.locator('.opening-original')).toContainText('For some television time')
  expect(errors).toEqual([])
})

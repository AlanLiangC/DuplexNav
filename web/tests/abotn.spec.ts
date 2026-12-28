import { expect, test } from '@playwright/test'
import { button, listen, login, shot } from './support'

const batch = process.env.ABOTN_ARCHIVE || 'abotn-pointnav-smoke-9'
const url = '#page=abotn&batch=' + batch

test('ABotN split catalog, archive replay and motion trace', async ({ page }) => {
  const errors = listen(page)
  await login(page, url + '&track=poi&case=1')
  await expect(page.locator('.ab-page h2')).toContainText('麦当劳')
  await expect(page.locator('.ab-batch select')).toHaveValue(batch)
  await expect(page.locator('.ab-map')).toBeVisible()
  const player = page.locator('.ab-film video')
  await player.evaluate(async (el: HTMLVideoElement) => {
    await el.play()
  })
  await expect.poll(() => player.evaluate((v: HTMLVideoElement) => v.currentTime)).toBeGreaterThan(0.3)
  await player.evaluate((el: HTMLVideoElement) => el.pause())
  await shot(page, 'abotn-poi')
  for (const [split, n] of [
    ['PointBench 室外', 225],
    ['PointBench 室内', 240],
    ['POIBench', 163],
  ] as const) {
    await page.getByRole('button', { name: new RegExp(split) }).click()
    await expect(page.locator('.ab-list button')).toHaveCount(n)
    await expect(player).toBeVisible()
  }
  await page.getByRole('searchbox').fill('便利蜂')
  await page.locator('.ab-list button').first().click()
  await expect(page.locator('.ab-page h2')).toContainText('便利蜂')
  await page.reload()
  await expect(page.locator('.ab-page h2')).toContainText('便利蜂')
  await expect(page.locator('.ab-map')).toBeVisible()
  for (const width of [1024, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 850 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    if (width === 390) await shot(page, 'abotn-mobile')
  }
  await button(page, '导航工作台').click()
  await expect(page.locator('.episode-id')).toBeVisible()
  expect(errors).toEqual([])
})

test('ABotN launches and publishes a real POI episode', async ({ page }) => {
  test.skip(!process.env.DUPLEX_ABOTN_LIVE, 'Starts a real 3DGS renderer and calls LightNav')
  test.setTimeout(360000)
  const errors = listen(page)
  await login(page, url + '&track=poi&case=4')
  await expect(page.locator('.ab-page h2')).toContainText('#004')
  const response = page.waitForResponse(
    (r) => r.url().endsWith('/v1/abotn/runs') && r.request().method() === 'POST',
  )
  await button(page, '评测此任务').click()
  const post = await response
  expect(post.status()).toBe(202)
  const { id } = await post.json()
  console.log('ABotN run', id)
  await expect(page.locator('.ab-batch select')).toHaveValue(id)
  await expect(page.locator('.ab-map')).toBeVisible({ timeout: 320000 })
  await expect(page.locator('.ab-film video')).toHaveAttribute(
    'src',
    new RegExp(id + '/poi/4/playback.mp4'),
  )
  const score = await page.request.get('/v1/abotn/runs/' + id + '/poi/4/result.json')
  expect((await score.json()).steps).toBeGreaterThan(0)
  await shot(page, 'abotn-live')
  expect(errors).toEqual([])
})

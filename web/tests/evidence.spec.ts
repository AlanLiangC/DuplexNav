import { expect, test } from '@playwright/test'
import { button, listen, login, shot, status } from './support'

test('linked observation and close-up support two-frame inspection, mobile and video seeks', async ({
  page,
}) => {
  const run = process.env.DUPLEX_EVIDENCE_RUN
  test.skip(!run, 'Needs a completed visit with an evidence-backed result')
  const errors = listen(page)
  await login(page, '#n=' + (process.env.EVIDENCE_TASK || '288') + '&run=' + run)
  await expect(page.locator('.camera video')).toBeVisible()
  const snap = await status(page)
  const visit = snap.state?.tasks.find((t) => t.report_id && t.review === 'matched')
  expect(visit).toBeTruthy()
  const before = visit!.reference_frames!.at(-1)!
  const after = visit!.review_anchor ?? visit!.evidence.at(-1)!
  const number = (key: string) => Number(key.split(':').at(-1))
  await page.getByRole('tab', { name: /任务图/ }).click()
  await page.locator('.tree-node .evidence[title="' + after + '"]').click()
  const d = page.getByRole('dialog')
  await expect(d).toBeVisible()
  await expect(d.getByRole('combobox', { name: '查看画面' })).toHaveValue(after)
  await button(page, '双帧对照').click()
  const one = d.getByRole('combobox', { name: '第一张画面' })
  const two = d.getByRole('combobox', { name: '第二张画面' })
  await expect(one).toHaveValue(before)
  await expect(two).toHaveValue(after)
  await expect
    .poll(() =>
      d.locator('img').evaluateAll((images: HTMLImageElement[]) => images.map((i) => i.naturalWidth)),
    )
    .toEqual([640, 640])
  const target = d.getByRole('img', { name: '模型指向 · 帧 ' + number(after) })
  if (visit!.review_distance_m != null) {
    await expect(target).toBeVisible()
    await expect(d.getByText('约 ' + visit!.review_distance_m.toFixed(2) + ' m')).toBeVisible()
    await expect(d.getByText('达到近景阈值')).toBeVisible()
    await button(page, '隐藏标记').click()
    await expect(target).toHaveCount(0)
    await button(page, '显示标记').click()
    await expect(target).toBeVisible()
  }
  await shot(page, 'evidence-pair')
  await button(page, '交换').click()
  await expect(one).toHaveValue(after)
  await expect(two).toHaveValue(before)
  expect(await one.locator('option:disabled').getAttribute('value')).toBe(before)
  await button(page, '交换').click()
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 })
    await expect.poll(() => d.evaluate((e) => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(1)
    await shot(page, 'evidence-pair-' + width)
  }
  await one.selectOption(snap.state!.home_anchor!)
  await expect(one).toHaveValue(snap.state!.home_anchor!)
  if (visit!.review_distance_m != null) {
    await expect(target).toBeVisible()
    await expect(d.getByRole('img', { name: '模型指向 · 帧 0', exact: true })).toHaveCount(0)
  }
  await button(page, '定位到帧 ' + number(after)).click()
  await expect(d).not.toBeVisible()
  await expect
    .poll(() => page.locator('.camera video').evaluate((v: HTMLVideoElement) => v.currentTime))
    .toBeCloseTo(number(after) / 50, 1)
  await page.locator('.tree-node .evidence[title="' + after + '"]').click()
  await button(page, '双帧对照').click()
  await button(page, '单帧查看').click()
  await expect(d.locator('.frame-shot')).toHaveCount(1)
  await page.keyboard.press('Escape')
  await expect(d).not.toBeVisible()
  expect(errors).toEqual([])
})

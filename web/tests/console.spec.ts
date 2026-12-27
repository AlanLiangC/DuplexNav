import { expect, test } from '@playwright/test'
import { button, listen, login, shot } from './support'

test('login, bilingual instructions, controls and filters', async ({ page }) => {
  const errors = listen(page)
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '连接导航工作台' })).toBeVisible()
  await login(page)
  await expect(page.locator('h1')).toContainText('床边')
  await button(page, '英文原文').click()
  await expect(page.locator('h1')).toContainText('Go to the light wooden bed')
  await page.keyboard.press('ArrowLeft')
  await expect(page.locator('.episode-id')).toContainText('340')
  await page.keyboard.press('ArrowRight')
  await expect(page.locator('.episode-id')).toContainText('341')
  await button(page, '隐藏局部轨迹').click()
  await expect(page.locator('.radar')).toHaveCount(0)
  await button(page, '显示局部轨迹').click()
  await expect(page.locator('.radar')).toBeVisible()
  await page.keyboard.press('Control+k')
  const picker = page.getByRole('dialog')
  await picker.getByRole('textbox').fill('#235')
  await expect(picker.locator('.library-item')).toHaveCount(1)
  await picker.locator('.library-item').click()
  await expect(page.locator('.episode-id')).toContainText('235')
  await button(page, '运行参数').click()
  await page.getByLabel('随机种子').fill('100')
  await button(page, '0.90 m').click()
  await button(page, '主动观察方式').click()
  await page.getByRole('option', { name: '仅事件' }).click()
  await button(page, '应用参数').click()
  await expect(page.locator('.limit')).toHaveText('0.90 m')
  await page.getByRole('button', { name: '你还记得我们从哪儿出发吗？' }).click()
  const draft = page.getByRole('textbox', { name: '导航指令' })
  await expect(draft).toHaveValue(/从哪儿/)
  await expect(button(page, '预览出发指令')).toBeEnabled()
  await button(page, '指令类型').click()
  await page.getByRole('option', { name: '更改目标' }).click()
  await expect(button(page, '指令类型')).toHaveText('更改目标')
  await button(page, '任务库').click()
  await button(page, '筛选场景').click()
  await page.getByRole('option', { name: /Scene046/ }).click()
  await button(page, '筛选类型').click()
  await page.getByRole('option', { name: /回溯/ }).click()
  await expect(page.locator('.library-item').first()).toBeVisible()
  await page.getByRole('textbox').fill('#341')
  await expect(page.locator('.library-item')).toHaveCount(1)
  await button(page, '批量评测').click()
  await button(page, '选中所有结果').click()
  await button(page, '配置评测').click()
  await expect(page.getByRole('dialog')).toContainText('1 个任务')
  await button(page, '取消').click()
  await button(page, '取消多选').click()
  await page.locator('.library-item').click()
  await expect(page.locator('.episode-id')).toHaveText('#341')
  await button(page, '快捷键与帮助').click()
  await expect(page.getByRole('dialog')).toContainText('Space')
  await page.keyboard.press('Escape')
  await button(page, '查看服务状态').click()
  await expect(page.getByRole('dialog')).toContainText('GPU')
  await button(page, '退出登录').click()
  await button(page, '退出登录').click()
  await expect(page.getByLabel('访问密钥')).toBeVisible()
  expect(errors).toEqual([])
})
test('mobile and desktop viewports, readable actions and no horizontal overflow', async ({ page }) => {
  const errors = listen(page)
  await login(page)
  for (const [width, height] of [
    [1440, 900],
    [1366, 768],
    [1280, 720],
    [1024, 768],
    [920, 700],
    [768, 1024],
    [390, 844],
    [360, 740],
    [320, 640],
  ]) {
    await page.setViewportSize({ width, height })
    await page.getByRole('button', { name: /开始导航/ }).waitFor()
    const { windowWidth, scrollWidth, top, bottom, cut } = await page.evaluate(() => {
      const el = document.querySelector('.action-bar .start')!
      const { top, bottom } = el.getBoundingClientRect()
      const cut = [
        ...document.querySelectorAll(
          '.modes button,.episode-row button,.action-bar .start,.inspector-tabs button',
        ),
      ].some((b) => b.scrollWidth > b.clientWidth + 2)
      return { windowWidth: innerWidth, scrollWidth: document.body.scrollWidth, top, bottom, cut }
    })
    expect(scrollWidth, 'overflow at ' + width).toBeLessThanOrEqual(windowWidth + 1)
    expect(cut, 'clipped controls at ' + width).toBe(false)
    expect(top).toBeGreaterThan(0)
    expect(bottom, 'start below initial viewport at ' + width).toBeLessThanOrEqual(height)
  }
  for (const name of ['任务库', '运行记录', '结果对比']) {
    await button(page, name).click()
    await expect(page.locator('h1')).toHaveText(name)
    await expect.poll(() => page.evaluate(() => document.body.scrollWidth <= innerWidth + 1)).toBe(true)
  }
  expect(errors).toEqual([])
})
test('completed experiment replay, time seek, evidence and paired statistics', async ({ page }) => {
  test.skip(process.env.DUPLEX_ARCHIVES !== '1', 'Requires local experiment archives')
  const errors = listen(page)
  await login(page, '#run=lab-text-341-s42&n=341')
  await expect(page.locator('.camera video')).toBeVisible()
  await page.locator('.evidence').first().click()
  await expect(page.locator('.frame-shot')).toBeVisible()
  await page.keyboard.press('Escape')
  await page.getByRole('tab', { name: /任务图/ }).click()
  await expect(page.locator('.graph')).toContainText('本局起点')
  await page.getByRole('tab', { name: '时间线' }).click()
  await page.locator('.event-time:enabled').first().click()
  await expect
    .poll(() => page.locator('video').evaluate((el: HTMLVideoElement) => el.currentTime))
    .toBeGreaterThan(0)
  await button(page, '下载本局产物').click()
  const link = page.getByRole('link', { name: '下载 events.jsonl' })
  const [download] = await Promise.all([page.waitForEvent('download'), link.click()])
  expect(download.suggestedFilename()).toBe('events.jsonl')
  await page.keyboard.press('Escape')
  await button(page, '运行记录').click()
  await page.getByRole('textbox').fill('h10-duplex-055-s42')
  await page.locator('.history-row').first().click()
  await expect(page.locator('.result-row').first()).toBeVisible({ timeout: 18000 })
  await page.getByRole('dialog').getByRole('textbox').fill('001')
  await expect(page.locator('.result-row')).toHaveCount(1)
  await shot(page, 'run-details')
  await page.keyboard.press('Escape')
  await button(page, '结果对比').click()
  await expect(page.locator('.stat-bar')).toHaveCount(17, { timeout: 21000 })
  await button(page, '仅看成败变化').click()
  await expect(page.locator('.pair-row').first()).toBeVisible()
  await page.locator('.pair-row button').first().click()
  await expect(page.locator('.episode-id')).toBeVisible()
  expect(errors).toEqual([])
})

test('estimated route, image evidence and linked movie seek work on mobile too', async ({ page }) => {
  test.skip(process.env.DUPLEX_ARCHIVES !== '1', 'Requires local spatial trial')
  const errors = listen(page)
  await login(page, '#run=' + (process.env.SPATIAL_ARCHIVE ?? 'spatial-p1') + '&n=1')
  await expect(page.locator('.camera video')).toBeVisible()
  await page.getByRole('tab', { name: /任务图/ }).click()
  const trail = page.getByRole('region', { name: '单目路线估计' })
  const slider = trail.getByRole('slider', { name: '选择路线观测帧' })
  await slider.press('Home')
  await expect(trail).toContainText('初始观测')
  await trail.getByRole('button', { name: '帧 0', exact: true }).click()
  await expect(page.locator('.frame-shot')).toBeVisible()
  await page.keyboard.press('Escape')
  await slider.press('ArrowRight')
  await trail.getByRole('button', { name: '定位录像' }).click()
  await expect
    .poll(() => page.locator('.camera video').evaluate((el: HTMLVideoElement) => el.currentTime))
    .toBeGreaterThan(0)
  await slider.press('End')
  await slider.press('ArrowLeft')
  await trail.scrollIntoViewIfNeeded()
  await shot(page, 'route')
  await page.setViewportSize({ width: 375, height: 810 })
  await slider.press('Home')
  await expect(trail).toContainText('初始观测')
  await trail.getByRole('button', { name: '最新' }).click()
  await expect(trail).not.toContainText('初始观测')
  await expect.poll(() => page.evaluate(() => document.body.scrollWidth <= innerWidth + 1)).toBe(true)
  await shot(page, 'route-mobile')
  expect(errors).toEqual([])
})

test('filter scored pairs, export selected data and seek two real SDK movies together', async ({
  page,
}) => {
  test.skip(process.env.DUPLEX_ARCHIVES !== '1', 'Needs the full comparison archives')
  test.setTimeout(100000)
  const errors = listen(page)
  await login(page)
  await button(page, '结果对比').click()
  await expect(page.locator('.pair-totals')).toContainText('21.75', { timeout: 20000 })
  await expect(page.locator('.pair-totals')).toContainText('173 / 570')
  await expect(page.locator('.pair-totals')).toContainText('3.75%')
  const interval = page.getByRole('button', { name: /成功率差的 95% 置信区间/ })
  await expect(interval).toContainText('+16.47 至 +27.71')
  await interval.click()
  await expect(page.locator('.ci-detail')).toContainText('5000 次')
  await expect(page.locator('.ci-detail')).toContainText('均失败 293 局')
  await interval.click()
  await button(page, '交换 A 和 B').click()
  await expect(page.locator('.pair-shift')).toContainText('-21.75')
  await expect(interval).toContainText('-27.71 至 -16.47')
  await button(page, '交换 A 和 B').click()
  await button(page, '筛选多目标').click()
  await expect(page.getByText('逐局对照 · 53')).toBeVisible()
  await button(page, '清除分组').click()
  await page.getByRole('textbox').fill('#235')
  await expect(page.locator('.pair-row')).toHaveCount(1)
  const [csv] = await Promise.all([page.waitForEvent('download'), button(page, '下载筛选结果 CSV').click()])
  const stream = await csv.createReadStream()
  let data = ''
  for await (const chunk of stream) data += chunk.toString()
  expect(data.trim().split('\n')).toHaveLength(2)
  expect(data).toContain('"235"')
  await button(page, '并排回放 235').click()
  const videos = page.locator('.video-pair video')
  await expect(videos).toHaveCount(2)
  const read = () =>
    videos.evaluateAll((els) =>
      els.map((el) => {
        const v = el as HTMLVideoElement
        return { t: v.currentTime, d: v.duration, r: v.playbackRate, paused: v.paused }
      }),
    )
  await expect(button(page, '同步播放')).toBeEnabled({ timeout: 16000 })
  await button(page, '同步播放').click()
  await expect.poll(async () => (await read()).every((v) => v.t > 0.5 && !v.paused)).toBe(true)
  await button(page, '同步暂停').click()
  await expect.poll(async () => (await read()).every((v) => v.paused)).toBe(true)
  await button(page, '前进五秒').click()
  await expect.poll(async () => (await read()).every((v) => v.t > 5)).toBe(true)
  const frames = await read()
  expect(Math.abs(frames[0].t - frames[1].t)).toBeLessThan(0.27)
  const seek = async (time: number) => {
    await page.locator('.paired-controls input').evaluate((el, t) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      setter.call(el, String(t))
      el.dispatchEvent(new Event('input', { bubbles: true }))
    }, time)
  }
  const sizes = frames.map((v) => v.d)
  if (Math.max(...sizes) - Math.min(...sizes) > 3) {
    await seek(Math.min(...sizes) + 1)
    await expect(page.locator('.pair-film').getByText('已结束')).toHaveCount(1)
    await button(page, '同步播放').click()
    await seek(2)
    await expect.poll(async () => (await read()).every((v) => !v.paused && v.t < 9)).toBe(true)
    await button(page, '同步暂停').click()
  }
  await button(page, '切换播放速度').click()
  await button(page, '同步播放').click()
  await expect.poll(async () => (await read()).every((v) => v.r === 2 && !v.paused)).toBe(true)
  await button(page, '同步暂停').click()
  await shot(page, 'paired-videos')
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 })
    expect(await page.locator('dialog').evaluate((d) => d.scrollWidth <= d.clientWidth + 1)).toBe(true)
    await shot(page, 'paired-videos-' + width)
  }
  await page.keyboard.press('Escape')
  await expect(videos).toHaveCount(0)
  expect(errors).toEqual([])
})

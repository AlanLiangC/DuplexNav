import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { button, launch, listen, log, out, shot, status } from './support'
import { device } from './device'
import type { Page } from '@playwright/test'
async function play(page: Page, name: string) {
  const sound = fs
    .readFileSync(path.join(process.env.SPEECH_DIR || '../artifacts/verification/speech', name + '.wav'))
    .toString('base64')
  await page.evaluate((data) => window.testMic.play(data), sound)
  console.log('Playing', name)
}

test.describe('real-time browser speech', () => {
  test.skip(process.env.DUPLEX_SPEECH !== '1', 'Requires exclusive access to AmphionLive, ASR and the lab')
  test.setTimeout(20 * 60 * 1000)
  test('288 hold, interrupt assistant, retrieve initial observation and resume by voice', async ({
    page,
  }) => {
    const errors = listen(page)
    await device(page)
    const id = await launch(page, 288)
    await expect(button(page, '开启麦克风')).toBeEnabled({ timeout: 160000 })
    await button(page, '全屏查看').click()
    await button(page, '全屏开启麦克风').click()
    await expect(page.getByRole('group', { name: '全屏控制' })).toContainText('聆听', { timeout: 50000 })
    await expect(page.locator('.mic-status')).toContainText('聆听', { timeout: 50000 })
    await expect.poll(() => page.evaluate(() => window.testMic.sent)).toBeGreaterThan(5)
    const initial = (await status(page)).state!
    await play(page, 'pause')
    await expect(button(page, '全屏继续导航')).toBeEnabled({ timeout: 19000 })
    const held = (await status(page)).state!
    expect(held.state).toBe('HELD')
    await expect
      .poll(() => page.evaluate(() => window.testMic.outputs), { timeout: 21000, intervals: [50, 80, 120] })
      .toBeGreaterThan(0)
    await play(page, 'origin')
    await page.screenshot({ path: path.join(out, 'mic-fullscreen.png') })
    await button(page, '退出全屏').click()
    await shot(page, 'mic-interrupt')
    await expect(page.locator('.messages .user').last()).toContainText(/出发|哪儿/, { timeout: 14000 })
    await expect(page.locator('.messages .evidence').last()).toBeVisible()
    expect((await status(page)).state?.state).toBe('HELD')
    await expect
      .poll(() => page.evaluate(() => window.testMic.feedback.some((e) => e.heard)), { timeout: 22500 })
      .toBe(true)
    await shot(page, 'mic-held')
    await button(page, '停止语音播放').click()
    expect((await status(page)).state?.state).toBe('HELD')
    await button(page, '开启语音播放').click()
    await play(page, 'resume')
    await expect
      .poll(async () => (await status(page)).state?.submitted ?? 0, { timeout: 30000 })
      .toBeGreaterThan(held.submitted)
    const after = (await status(page)).state!
    expect(after.session_id).toBe(initial.session_id)
    expect(after.home_anchor).toBe(initial.home_anchor)
    await shot(page, 'mic-resume')
    const mic = await page.evaluate(() => {
      const { sent, inputs, outputs, feedback, partials } = window.testMic
      return { sent, inputs, outputs, feedback, partials }
    })
    console.log('Input packets and playback feedback', mic)
    fs.writeFileSync(path.join(out, 'mic-' + id + '.json'), JSON.stringify(mic, null, 2))
    await page.locator('.composer-actions').getByRole('button', { name: '关闭麦克风' }).click()
    await expect(page.locator('.mic-status')).toHaveCount(0)
    await expect
      .poll(async () => (await status(page)).run.status, {
        timeout: 15 * 60 * 1000,
        intervals: [1000, 3000, 5000],
      })
      .toBe('completed')
    const snap = await status(page)
    console.log(
      'Speech experiment official result',
      snap.run.run_id,
      snap.summary?.reason,
      snap.summary?.earned,
      '/',
      snap.summary?.possible,
    )
    const events = await log(page)
    const commands = events.filter((e) => e.kind === 'command.accepted')
    expect(commands.map((e) => e.payload.intent)).toEqual(['hold', 'query', 'resume'])
    expect(events.filter((e) => e.kind === 'motion.held')).toHaveLength(1)
    const file = `episodes/0288/attempts/0001/audio-events.jsonl`
    const resp = await page.request.get(`/v1/runs/${id}/files/${file}`)
    expect(resp.status()).toBe(200)
    const audio = (await resp.text())
      .trim()
      .split('\n')
      .map((x) => JSON.parse(x))
    const final = audio.find((e) => e.kind === 'session.ended')
    expect(final.payload.output_samples).toBeGreaterThan(0)
    expect(audio.filter((e) => e.kind === 'user.text')).toHaveLength(3)
    expect(
      audio.filter((e) => e.kind === 'playback.flushed' && e.payload.dropped_ms > 0).length,
    ).toBeGreaterThan(0)
    expect(audio.some((e) => e.kind === 'playback.drained' && e.payload.heard_text)).toBeTruthy()
    expect(mic.outputs).toBeGreaterThan(0)
    expect(mic.sent).toBeGreaterThan(120)
    expect(errors).toEqual([])
    await page.reload()
    await page.getByRole('tab', { name: '时间线' }).click()
    await button(page, '筛选时间线').click()
    await page.getByRole('option', { name: '对话与视觉' }).click()
    await expect(page.locator('.timeline')).toContainText('语音转写已确认')
    await shot(page, 'mic-replay')
  })
})

import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { createHash } from 'node:crypto'
import { button, launch, listen, log, out, shot, status } from './support'
import { device } from './device'

test('questions and negations leave the session intact before an explicit hold', async ({ page }) => {
  test.skip(
    process.env.DUPLEX_MANDARIN !== '1',
    'Needs the G1+ lab, microphone capacity and the Uncle_Fu clips',
  )
  test.setTimeout(18 * 60 * 1000)
  const input = path.resolve(process.env.MANDARIN_PCM ?? '../artifacts/verification/challenge-Uncle_Fu')
  const index = JSON.parse(fs.readFileSync(path.join(input, 'index.json'), 'utf8'))
  const sequence = ['negative', 'quote', 'hold-later', 'resume-polite']
  const cases = sequence.map((name) => {
    const prompt = index.utterances[name]
    const pcm = fs.readFileSync(path.join(input, name + '.wav'))
    expect(createHash('sha256').update(pcm).digest('hex')).toEqual(prompt.sha256)
    return { name, intent: prompt.intent, sha256: prompt.sha256, data: pcm.toString('base64') }
  })
  const problems = listen(page)
  await device(page)
  const id = await launch(page, 288)
  await expect(button(page, '开启麦克风')).toBeEnabled({ timeout: 160000 })
  await button(page, '开启麦克风').click()
  await expect(page.locator('.mic-status')).toContainText('聆听', { timeout: 50000 })
  await expect.poll(() => page.evaluate(() => window.testMic.sent)).toBeGreaterThan(5)
  const initial = (await status(page)).state!
  const traces = []
  let heldCount = -1
  for (const [i, c] of cases.entries()) {
    const start = await page.evaluate((wave) => {
      const marker = { frame: window.testMic.sent, client_ms: performance.now() }
      return window.testMic.play(wave).then(() => marker)
    }, c.data)
    await expect
      .poll(async () => (await log(page)).filter((e) => e.kind === 'command.accepted').length, {
        timeout: 18000,
        intervals: [200, 250, 400],
      })
      .toBe(i + 1)
    const events = await log(page)
    const accepted = events.filter((e) => e.kind === 'command.accepted').at(-1)!
    const received = events.filter((e) => e.kind === 'command.received').at(-1)!
    const snap = (await status(page)).state!
    const record = {
      ...start,
      clip: c.name,
      sha256: c.sha256,
      expected: c.intent,
      heard: received.payload.text,
      intent: accepted.payload.intent,
      version: snap.goal_version,
      submitted: snap.submitted,
    }
    console.log(record)
    traces.push(record)
    fs.writeFileSync(
      path.join(out, `mandarin-${id}.json`),
      JSON.stringify({ id, speaker: index.speaker, traces }, null, 2),
    )
    expect(accepted.payload.intent).toBe(c.intent)
    expect(snap.session_id).toBe(initial.session_id)
    expect(snap.home_anchor).toBe(initial.home_anchor)
    if (i < 2) {
      expect(snap.goal_version).toBe(initial.goal_version)
      expect(events.some((e) => e.kind === 'motion.held')).toBe(false)
    }
    if (i === 1) {
      await expect
        .poll(async () => (await status(page)).state!.submitted, { timeout: 30000 })
        .toBeGreaterThan(initial.submitted)
      await shot(page, 'mandarin-talk')
    }
    if (c.intent === 'hold') {
      await expect.poll(async () => (await status(page)).state!.state, { timeout: 25000 }).toBe('HELD')
      heldCount = (await status(page)).state!.submitted
      await shot(page, 'mandarin-hold')
    }
  }
  expect(heldCount).toBeGreaterThan(0)
  await expect
    .poll(async () => (await status(page)).state!.submitted, { timeout: 40000 })
    .toBeGreaterThan(heldCount)
  await page.locator('.composer-actions').getByRole('button', { name: '关闭麦克风' }).click()
  await expect(page.locator('.mic-status')).toHaveCount(0)
  await expect
    .poll(async () => (await status(page)).run.status, {
      timeout: 15 * 60 * 1000,
      intervals: [1000, 2000, 4000],
    })
    .toBe('completed')
  const final = await log(page)
  expect(final.filter((e) => e.kind === 'command.accepted').map((e) => e.payload.intent)).toEqual([
    'ack',
    'query',
    'hold',
    'resume',
  ])
  expect(final.filter((e) => e.kind === 'motion.held')).toHaveLength(1)
  expect((await status(page)).summary?.replay_match).toBe(true)
  expect(problems).toEqual([])
})

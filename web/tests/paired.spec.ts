import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { createHash } from 'node:crypto'
import { device } from './device'
import { button, launch, listen, log, shot, status } from './support'

const input = path.resolve(process.env.PAIRED_PCM ?? '../artifacts/verification/paired_live_pcm')
const result = path.resolve(process.env.PAIRED_OUT ?? '../artifacts/verification/paired_browser')
const protocol = path.resolve('../configs/interventions')
type Prompt = {
  after_action: number
  offset_ms: number
  command: { event_id: string; text: string }
  expect: string
}

// The reference intent and original Chinese stay in the test process. The
// app sees only audio, with a real-time microphone clock and concurrent output.
test.describe('matched microphone streams', () => {
  test.skip(process.env.DUPLEX_PAIRED !== '1', 'Uses actual voice services and G1+')
  test.setTimeout(30 * 60 * 1000)
  for (const n of [235, 288, 341, 365, 370]) {
    test(`${n} browser microphone`, async ({ page }) => {
      const index = JSON.parse(fs.readFileSync(path.join(input, 'index.json'), 'utf8'))
      const plan: Prompt[] = JSON.parse(fs.readFileSync(path.join(protocol, n + '.json'), 'utf8'))
      const clips = plan.map((row) => {
        const name = row.command.event_id,
          clip = index.utterances[name]
        expect(clip.text).toBe(row.command.text)
        expect(clip.intent).toBe(row.expect)
        const pcm = fs.readFileSync(path.join(input, name + '.wav'))
        expect(createHash('sha256').update(pcm).digest('hex')).toEqual(clip.sha256)
        return {
          name,
          after: row.after_action,
          offset: row.offset_ms,
          sha256: clip.sha256,
          data: pcm.toString('base64'),
          ms: (1000 * clip.samples) / clip.sample_rate,
        }
      })
      fs.mkdirSync(result, { recursive: true })
      const report = path.join(result, n + '.json')
      expect(fs.existsSync(report), 'Select a new PAIRED_OUT directory to preserve prior attempts').toBe(
        false,
      )
      const errors = listen(page)
      await device(page)
      const id = await launch(page, n)
      const record = {
        number: n,
        run_id: id,
        started_utc: new Date().toISOString(),
        source: 'Chromium AudioWorklet with synthetic MediaStream',
        speaker: index.speaker,
        protocol: plan,
      }
      const save = (more: object) =>
        fs.writeFileSync(report, JSON.stringify({ ...record, ...more }, null, 2))
      const snapshot = () =>
        page.evaluate(() => {
          const {
            events: client_events,
            sent: sent_packets,
            inputs: received_samples,
            outputs,
            feedback,
            partials,
          } = window.testMic
          return { client_events, sent_packets, received_samples, outputs, feedback, partials }
        })
      save({})
      await expect(button(page, '开启麦克风')).toBeEnabled({ timeout: 160000 })
      await button(page, '开启麦克风').click()
      await expect(page.locator('.mic-status')).toContainText('聆听', { timeout: 50000 })
      await expect.poll(() => page.evaluate(() => window.testMic.sent)).toBeGreaterThan(5)
      for (const clip of clips) {
        await page.waitForFunction(
          ({ after, offset }) => {
            const observed = Object.values(window.testMic.boundaries)
            return (
              performance.now() >= observed[after - 1] + offset ||
              document.querySelector('.mic-status') === null
            )
          },
          { after: clip.after, offset: clip.offset },
          { timeout: 120000, polling: 20 },
        )
        if (!(await page.locator('.mic-status').count())) break
        const sample = await page.evaluate(async ({ data, ms, sha256, name }) => {
          const mic = window.testMic
          const event = {
            name,
            sha256,
            after: Object.keys(mic.boundaries).length,
            frame: mic.sent,
            client_ms: performance.now(),
          }
          mic.events.push({ ...event, kind: 'clip.start' })
          await mic.play(data)
          await new Promise((resolve) => setTimeout(resolve, ms))
          mic.events.push({ name, kind: 'clip.end', client_ms: performance.now(), frame: mic.sent })
          return event
        }, clip)
        console.log('Played', sample.name, 'frame', sample.frame, 'after', sample.after)
        save(await snapshot())
        await page.waitForTimeout(2650)
      }
      await shot(page, 'paired-browser-' + n)
      const stop = page.locator('.composer-actions').getByRole('button', { name: '关闭麦克风' })
      if (await stop.count()) {
        await page.waitForTimeout(8400)
        if (await stop.count()) await stop.click()
      }
      const mic = await snapshot()
      save(mic)
      await expect
        .poll(async () => (await status(page)).run.status, {
          timeout: 22 * 60 * 1000,
          intervals: [1000, 3000, 5000],
        })
        .toBe('completed')
      const snap = await status(page)
      const events = await log(page)
      const commands = events.filter((e) => e.kind === 'command.accepted').map((e) => e.payload.intent)
      const score = snap.summary
      save({
        ...mic,
        commands,
        completed_utc: new Date().toISOString(),
        status: snap.run.status,
        reason: score?.reason,
        success: score?.success,
        earned: score?.earned,
        possible: score?.possible,
      })
      console.log(
        'Final',
        n,
        id,
        commands,
        score?.reason,
        score?.earned,
        '/',
        score?.possible,
        'samples',
        mic.outputs,
      )
      expect(commands).toEqual(plan.map((r) => r.expect))
      expect(mic.sent_packets).toBeGreaterThan(0)
      expect(errors).toEqual([])
    })
  }
})

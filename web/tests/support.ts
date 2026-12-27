import { expect } from '@playwright/test'
import type { Page } from '@playwright/test'
import fs from 'node:fs'
import { createHmac, randomBytes } from 'node:crypto'
import path from 'node:path'
import type { Snapshot, LogEvent } from '../src/model'

const local = process.env.DUPLEX_LOCAL ?? path.resolve('../.local')
export const out = process.env.SCREENSHOTS ?? path.resolve('../artifacts/verification/web')
fs.mkdirSync(out, { recursive: true })
export async function login(page: Page, hash = '') {
  const nonce = randomBytes(24).toString('hex')
  const gateway = await page.request.get('/v1/health', {
    headers: { 'X-Duplex-Challenge': nonce },
    maxRedirects: 0,
  })
  if (gateway.status() === 401 && (await gateway.json()).detail === '请登录后访问') {
    const key = fs.readFileSync(path.join(local, 'console.key'), 'utf8').trim()
    const proof = createHmac('sha256', key)
      .update('console-proof-v1\0' + nonce)
      .digest('hex')
    if (gateway.headers()['x-duplex-proof'] !== proof) throw Error('Gateway proof failed')
    const res = await page.request.post('/v1/login', {
      maxRedirects: 0,
      data: { key },
      headers: { 'X-Duplex-Client': 'cli' },
    })
    expect(res.status()).toBe(200)
  } else {
    expect(gateway.status()).toBe(200)
    expect((await gateway.json()).protocol).toBe('duplex.v1')
  }
  await page.goto('/' + hash)
  await expect(page.locator('.brand')).toBeVisible()
}
export function listen(page: Page) {
  const errors: string[] = []
  page.on('pageerror', (e) => {
    errors.push(e.message)
    console.log(e.message)
  })
  page.on('console', (m) => {
    if (m.type() === 'error' && !m.text().includes('401')) console.log(m.text().slice(0, 170))
  })
  return errors
}
export const shot = async (page: Page, name: string) =>
  page.screenshot({ path: path.join(out, name + '.png'), fullPage: true })
export const button = (p: Page, name: string) => p.getByRole('button', { name, exact: true })
export async function status(p: Page): Promise<Snapshot> {
  const u = new URLSearchParams(new URL(p.url()).hash.slice(1))
  const r = await p.request.get(`/v1/runs/${u.get('run')}?episode=${u.get('n')}`)
  expect(r.status()).toBe(200)
  return r.json()
}
export async function log(p: Page) {
  const data = await status(p)
  const ep = String(data.number).padStart(4, '0')
  const a = String(data.attempt).padStart(4, '0')
  const file = `episodes/${ep}/attempts/${a}/events.jsonl`
  const r = await p.request.get(`/v1/runs/${data.run.run_id}/files/${file}`)
  expect(r.status()).toBe(200)
  return (await r.text())
    .trim()
    .split('\n')
    .map((x) => JSON.parse(x) as LogEvent)
}
export async function text(p: Page, value: string) {
  const field = p.getByRole('textbox', { name: '导航指令' })
  await field.fill(value)
  await field.press('Enter')
  await expect(field).toHaveValue('')
  await expect(p.locator('.user .bubble').filter({ hasText: value }).last()).toBeVisible({ timeout: 6000 })
}
export async function launch(
  page: Page,
  n: number,
  mode: '交互实验' | '真值调试' | '基准评测' = '交互实验',
) {
  await login(page, '#n=' + n)
  await button(page, mode).click()
  const label = mode === '交互实验' ? '开始导航' : mode === '基准评测' ? '开始评测' : '开始调试'
  await expect(page.getByRole('button', { name: new RegExp(label) })).toBeEnabled()
  await page.getByRole('button', { name: new RegExp(label) }).click()
  await expect(page).toHaveURL(/run=/)
  const id = new URLSearchParams(new URL(page.url()).hash.slice(1)).get('run')!
  console.log('Started', mode, id, n)
  await expect(page.getByText('控制端', { exact: true })).toBeVisible()
  return id
}

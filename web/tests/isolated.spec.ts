import { test, expect } from '@playwright/test'
import { button, launch, listen, login, shot, status } from './support'

test.describe('isolated deployment without a navigation connection', () => {
  test.skip(
    process.env.DUPLEX_ISOLATED !== '1',
    'Point at a separate gateway with an unavailable LightNav URL',
  )
  test('real run is disabled and rejected at the boundary', async ({ page }) => {
    await login(page)
    await expect(page.locator('.notice')).toContainText('LightNav')
    await expect(page.getByRole('button', { name: /开始导航/ })).toBeDisabled()
    await button(page, '基准评测').click()
    await expect(page.getByRole('button', { name: /开始评测/ })).toBeDisabled()
    const res = await page.request.post('/v1/runs', {
      data: { mode: 'home10_eval', episode_ids: [1], policy_profile: 'lightnav' },
      headers: { 'X-Duplex-Client': 'cli', 'X-Duplex-Tab': 'test-unavailable-browser' },
    })
    expect(res.status()).toBe(503)
    await expect(page.locator('.grid-view')).toHaveCount(0)
    await shot(page, 'offline')
  })
  test('grid remains separate, holds at a boundary, reclaims and reports without a score', async ({
    page,
    context,
  }) => {
    test.setTimeout(55000)
    const errors = listen(page)
    await launch(page, 341, '真值调试')
    await expect(page.locator('.grid-view')).toBeVisible()
    await button(page, '暂停').click()
    await expect(button(page, '继续导航')).toBeEnabled()
    const held = await status(page)
    expect(held.state?.state).toEqual('HELD')
    await page.locator('.grid-view svg').evaluate((node: SVGSVGElement) => {
      const [x, y] = [...node.querySelectorAll('circle')].map((c) => [
        c.cx.baseVal.value,
        c.cy.baseVal.value,
      ])[0]
      const xy = new DOMPoint(x, y).matrixTransform(node.getScreenCTM()!)
      node.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: xy.x, clientY: xy.y }))
    })
    await expect
      .poll(async () => (await status(page)).state?.goal_version)
      .toBeGreaterThan(held.state!.goal_version)
    await shot(page, 'grid')
    const other = await context.newPage()
    await other.goto(page.url())
    await expect(other.getByText('只读', { exact: true })).toBeVisible()
    await page.close()
    await expect(button(other, '接管控制')).toBeEnabled({ timeout: 20000 })
    await button(other, '接管控制').click()
    await expect(button(other, '继续导航')).toBeEnabled()
    await button(other, '继续导航').click()
    await expect(button(other, '暂停')).toBeEnabled()
    await button(other, '结束本局').click()
    await other.getByRole('dialog').getByRole('button', { name: '结束本局' }).click()
    await expect(other.locator('.action-bar')).toContainText('未评分')
    const end = await status(other)
    expect(end.run.mode).toBe('oracle_debug')
    expect(end.summary?.success).toBeUndefined()
    expect(errors).toEqual([])
  })
})

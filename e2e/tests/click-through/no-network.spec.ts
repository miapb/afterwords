import { expect, test } from '../../rig/app.ts'

test('without a network, meetings open and changes are saved', async ({ app }) => {
  const { page } = app
  await expect(page.getByText('Latest meeting')).toBeVisible()
  // What the browser sends when the last network goes away; the service on this PC still answers.
  await page.evaluate(() => window.dispatchEvent(new Event('offline')))

  await app.go('/meetings/3')
  await expect(page.getByRole('main').getByText('Open on 12 January.')).toBeVisible()

  await app.go('/action-items')
  const task = () => app.page.getByRole('checkbox', { name: /Pay the deposit/ })
  // The answer says that it is saved. Not check(), which can look before the page has drawn the tick.
  const saved = page.waitForResponse((answer) => answer.request().method() === 'PATCH')
  await task().click()
  expect((await saved).ok()).toBe(true)
  await expect(task()).toBeChecked()
  await app.restart()
  await app.go('/action-items')
  await expect(app.page.getByText('Check the contrast')).toBeVisible()
  await expect(task()).toBeHidden()
})

import { expect, test } from '../../rig/app.ts'
import { NOTES_SEEN } from '../../rig/base-app.ts'

test('what is new shows after an update until it is closed, and Settings has all of it', async ({ app }) => {
  // As after an update from 0.1.2: every version after that one is news.
  await app.page.evaluate((key) => localStorage.setItem(key, '0.1.2'), NOTES_SEEN)
  await app.page.reload()
  const news = app.page.getByRole('dialog', { name: 'What’s new in AfterWords' })
  await expect(news.getByRole('heading', { name: 'Version 0.2.0' })).toBeAttached()
  await expect(news.getByRole('heading', { name: 'Version 0.1.2' })).toHaveCount(0)

  // The keyboard is enough to read it and to put it away.
  const text = news.getByRole('region', { name: 'Changes' })
  await expect(text).toBeFocused()
  await app.page.keyboard.press('PageDown')
  await expect.poll(() => text.evaluate((area) => area.scrollTop)).toBeGreaterThan(0)
  await app.page.keyboard.press('Escape')
  await expect(news).toBeHidden()
  // The browser hides it first and tells the app a moment later; a reload in between would come too early.
  await expect.poll(() => app.page.evaluate((key) => localStorage.getItem(key), NOTES_SEEN)).not.toBe('0.1.2')

  await app.page.reload()
  await expect(app.page.locator('#sidebar').getByText('Bakery opening plan')).toBeVisible()
  await expect(news).toBeHidden()

  await app.go('/settings/updates')
  await app.page.getByRole('button', { name: 'Release notes' }).click()
  const all = app.page.getByRole('dialog', { name: 'Release notes' })
  await expect(all.getByRole('heading', { name: 'Version 0.1.0' })).toBeAttached()
  await all.getByRole('button', { name: 'Close' }).click()
  await expect(all).toBeHidden()
  // Beside the box closes it too, but not when selected text ends there.
  await app.page.getByRole('button', { name: 'Release notes' }).click()
  const heading = (await all.getByRole('heading', { name: 'Release notes' }).boundingBox())!
  await app.page.mouse.move(heading.x + 5, heading.y + 5)
  await app.page.mouse.down()
  await app.page.mouse.move(10, 300)
  await app.page.mouse.up()
  await expect(all).toBeVisible()
  await app.page.mouse.click(10, 300)
  await expect(all).toBeHidden()
})

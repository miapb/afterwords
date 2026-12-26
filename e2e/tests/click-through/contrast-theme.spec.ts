import type { Locator } from '@playwright/test'
import { expect, test } from '../../rig/app.ts'

/** What the eye gets of a control: its colours, not what the page says about it. */
const look = (control: Locator) =>
  control.evaluate(async (element) => {
    // Halfway through a change the colours are neither the one nor the other.
    await Promise.all(element.getAnimations({ subtree: true }).map((change) => change.finished))
    const { backgroundColor, borderBottomColor, outlineStyle } = getComputedStyle(element)
    return { backgroundColor, borderBottomColor, outlineStyle }
  })

test.beforeEach(async ({ app }) => {
  await app.page.emulateMedia({ forcedColors: 'active', reducedMotion: 'reduce' })
})

test('a contrast theme shows which page, meeting and tab is open', async ({ app }) => {
  const { page } = app
  await app.go('/meetings/1')
  const tabs = page.getByRole('main').getByRole('tab')
  await expect(tabs.first()).toHaveAttribute('aria-selected', 'true')
  expect((await look(tabs.first())).borderBottomColor).not.toBe((await look(tabs.nth(1))).borderBottomColor)

  const rows = page.locator('#sidebar [data-meeting]')
  const open = page.locator('#sidebar [data-meeting="1"]')
  await expect(open).toHaveAttribute('aria-current', 'true')
  const other = rows.and(page.locator(':not([aria-current])')).first()
  expect((await look(open)).backgroundColor).not.toBe((await look(other)).backgroundColor)

  const pages = page.locator('#sidebar')
  const meetings = pages.getByRole('button', { name: 'Meetings', exact: true })
  const actionItems = pages.getByRole('button', { name: /^Action items/ })
  expect((await look(meetings)).backgroundColor).not.toBe((await look(actionItems)).backgroundColor)
})

test('a contrast theme shows whether a panel is open, and gives buttons an edge', async ({ app }) => {
  const { page } = app
  await app.go('/meetings/1')
  const transcript = page.getByRole('main').getByRole('button', { name: 'Transcript', exact: true })
  await expect(transcript).toHaveAttribute('aria-pressed', 'true')
  const open = await look(transcript)
  await transcript.click()
  await expect(transcript).toHaveAttribute('aria-pressed', 'false')
  expect((await look(transcript)).backgroundColor).not.toBe(open.backgroundColor)
  // Any other button, without the focus ring.
  const ask = page.getByRole('main').getByRole('button', { name: 'Ask', exact: true })
  expect((await look(ask)).outlineStyle).toBe('solid')
})

test('a contrast theme shows a tick and a chosen option', async ({ app }) => {
  await app.go('/settings/transcription')
  const box = app.page.getByRole('main').getByRole('checkbox').first()
  await box.setChecked(true)
  const tick = await box.evaluate((element) => getComputedStyle(element, '::before').backgroundColor)
  expect((await look(box)).backgroundColor).not.toBe(tick)

  await app.go('/settings/appearance')
  const dark = app.page.getByRole('radio', { name: 'Dark' })
  await dark.check()
  // The dot is drawn in the background, with one colour for the dot and one around it.
  const drawn = await dark.evaluate((element) => getComputedStyle(element).backgroundImage)
  expect(new Set(drawn.match(/rgba?\([^)]*\)/g)).size).toBe(2)
  const around = drawn.match(/rgba?\([^)]*\)/g)?.at(-1)
  expect(around).not.toBe(await app.page.evaluate(() => getComputedStyle(document.body).backgroundColor))
})

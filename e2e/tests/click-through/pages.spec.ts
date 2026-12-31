import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from '../../rig/app.ts'
import { SETTINGS_GROUPS } from '../../../ui/src/features/settings/settingsSections.ts'

/** Each place, with words that are there only when it has opened. */
const PLACES: [place: string, words: string][] = [
  ['/', 'Latest meeting'],
  ['/meetings/1', 'Buy the second oven from the Voss supplier.'],
  ['/meetings/3', 'A meeting with an extremely long title'],
  ['/action-items', 'Follow up number 8'],
  ['/decisions', 'Buy the oven in Voss'],
  ['/standups', 'Shop standup'],
  // A new page of the settings is checked too, without a line here.
  ...SETTINGS_GROUPS.flatMap(({ items }) => items.map(({ id, label }): [string, string] => [`/settings/${id}`, label])),
]

/** Waits until a page stands still: it has its content, and nothing moves or fades any more. */
async function settled(page: Page) {
  await expect(page.getByRole('status').filter({ hasText: /^(Loading|Checking)/ })).toHaveCount(0)
  await page.evaluate(async () => {
    const moving = document.getAnimations().filter((a) => Number.isFinite(a.effect?.getComputedTiming().endTime))
    await Promise.all(moving.map((a) => a.finished.catch(() => undefined)))
  })
}

/** Texts whose column has no room left, so nobody can read them. Text only for screen readers is clipped on purpose. */
function squeezed(page: Page) {
  return page.evaluate(() => {
    const clipped = (el: Element | null): boolean => el !== null && (getComputedStyle(el).clip !== 'auto' || clipped(el.parentElement))
    const ownText = (el: Element) =>
      [...el.childNodes].map((node) => (node.nodeType === Node.TEXT_NODE ? node.textContent : '')).join('').trim()
    return [...document.querySelectorAll('body *')]
      .filter((el) => ownText(el).length > 3 && el.getBoundingClientRect().width < 16)
      .filter((el) => el.checkVisibility({ visibilityProperty: true }) && !el.closest('svg, option') && !clipped(el))
      .map(ownText)
  })
}

/** Parts that have to be scrolled sideways, such as a list with a name that is wider than it. */
function sideways(page: Page) {
  return page.evaluate(() =>
    [...document.querySelectorAll('body *:not(input, textarea)')]
      .filter((el) => /auto|scroll/.test(getComputedStyle(el).overflowX) && el.scrollWidth > el.clientWidth + 1)
      .filter((el) => el.checkVisibility({ visibilityProperty: true }))
      .map((el) => `${el.className}: ${String(el.scrollWidth)} in ${String(el.clientWidth)}`),
  )
}

async function check(page: Page, name: string) {
  await settled(page)
  await expect.soft(page.getByRole('main').getByRole('alert'), name).toHaveCount(0)
  const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
  const found = violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`)
  expect.soft(found, name).toEqual([])
  expect.soft(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `${name} is too wide`).toBeLessThanOrEqual(0)
  expect.soft(await sideways(page), `${name} scrolls sideways`).toEqual([])
  expect.soft(await squeezed(page), `${name} has text without room`).toEqual([])
}

for (const colorScheme of ['light', 'dark'] as const) {
  for (const width of [1440, 760]) {
    test.describe(`${colorScheme}, ${width} pixels wide`, () => {
      test.use({ colorScheme, viewport: { width, height: 900 } })

      test('every page can be read and used by everyone, and fits', async ({ app }) => {
        test.slow()
        const { page } = app
        const series = await app.newSeries('Shop standup', 'Standup')
        await app.api('PUT', '/meetings/5/series', { series_id: series.id })
        await app.api('POST', '/meetings/5/decisions', { kind: 'agreed', text: 'Buy the oven in Voss' })
        for (const [place, words] of PLACES) {
          await test.step(place, async () => {
            await app.go(place)
            await expect(page.getByRole('main').getByText(words).filter({ visible: true }).first(), place).toBeVisible()
            await check(page, place)
          })
        }
        await test.step('the latest meeting under the pointer', async () => {
          await app.go('/')
          await page.getByText('Latest meeting').hover()
          await check(page, 'the latest meeting under the pointer')
        })
        await test.step('search results', async () => {
          await app.go('/')
          if (width < 900) await page.getByRole('button', { name: 'Show the side menu' }).first().click()
          await page.getByPlaceholder('Search all meetings').fill('the')
          await expect(page.getByRole('list', { name: 'Search results' })).toBeVisible()
          await check(page, 'search results')
          // One tag has a name that is longer than the menu is wide.
          const tags = page.getByRole('list', { name: 'Search results' }).getByText(/, Weekly$| \+\d$/).filter({ hasNotText: 'quite a long name' })
          expect(await tags.evaluateAll((all) => all.filter((e) => e.scrollWidth > e.clientWidth).map((e) => e.textContent)), 'tags that are cut').toEqual([])
          expect(await tags.count()).toBeGreaterThan(5)
        })
      })
    })
  }
}

for (const width of [1280, 720]) {
  test(`long names fit, ${String(width)} wide`, async ({ app }) => {
    const { page } = app
    await page.setViewportSize({ width, height: 900 })
    const word = `Customer_call_${'recorded_on_the_phone_'.repeat(6)}end`
    const items = await app.api<{ id: number; meeting_id: number; task: string }[]>('GET', '/action-items')
    const meeting = items.find((item) => item.task === 'Order flour')?.meeting_id ?? 0
    await app.api('PATCH', `/meetings/${String(meeting)}`, { title: word })
    await app.api('PUT', `/meetings/${String(meeting)}/speakers/Speaker 2`, { display_name: word.slice(0, 100) })

    await app.go('/')
    const mine = page.getByRole('region', { name: 'Your action items' })
    await expect(mine.getByText(word)).toBeVisible()
    await settled(page)
    expect(await sideways(page)).toEqual([])
    // Nothing reaches out of the box, over what stands beside it.
    const box = await mine.boundingBox()
    const texts = await mine.getByText(word).evaluateAll((all) => all.map((el) => el.getBoundingClientRect().right))
    expect(Math.max(...texts)).toBeLessThanOrEqual((box?.x ?? 0) + (box?.width ?? 0))

    await app.go(`/meetings/${String(meeting)}`)
    await page.getByRole('button', { name: /^Tags: / }).click()
    await expect(page.getByRole('dialog', { name: 'Tags for this meeting' }).getByText('A tag with quite a long name')).toBeVisible()
    expect(await sideways(page)).toEqual([])
    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: /^Participants: / }).click()
    await expect(page.getByRole('dialog', { name: 'Participants' }).getByRole('listitem').first()).toBeVisible()
    expect(await sideways(page)).toEqual([])
    await page.keyboard.press('Escape')
    const transcript = page.getByRole('complementary', { name: 'Transcript' })
    if (!(await transcript.isVisible())) await page.getByRole('button', { name: 'Transcript', exact: true }).click()
    await expect(transcript.getByText(word.slice(0, 100)).first()).toBeVisible()
    await settled(page)
    expect(await sideways(page)).toEqual([])

    const series = await app.newSeries(word.slice(0, 80), 'Standup')
    await app.go(`/meetings/${String(meeting)}`)
    await page.getByRole('button', { name: /^Series: / }).click()
    await expect(page.getByRole('menuitemradio', { name: word.slice(0, 80) })).toBeVisible()
    expect(await sideways(page)).toEqual([])
    await app.api('PUT', `/meetings/${String(meeting)}/series`, { series_id: series.id })
    await app.api('POST', `/meetings/${String(meeting)}/decisions`, { kind: 'agreed', text: 'Buy the oven in Voss' })
    for (const place of ['/decisions', '/standups']) {
      await app.go(place)
      await expect(page.getByRole('main').getByRole('heading', { level: 1 })).toContainText('Customer_call')
      await settled(page)
      expect(await sideways(page), place).toEqual([])
    }
  })
}

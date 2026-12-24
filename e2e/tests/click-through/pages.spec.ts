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

async function check(page: Page, name: string) {
  await settled(page)
  await expect.soft(page.getByRole('main').getByRole('alert'), name).toHaveCount(0)
  const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
  const found = violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`)
  expect.soft(found, name).toEqual([])
  expect.soft(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `${name} is too wide`).toBeLessThanOrEqual(0)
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

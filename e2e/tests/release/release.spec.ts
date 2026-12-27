import { expect as expectPage, test as browserTest } from '@playwright/test'
import { test } from '../../rig/app.ts'
import type { InstalledApp } from '../../rig/installed-app.ts'
import { updateFromInside } from '../update/from-inside.ts'

/** The newest release, such as 0.4.0, or the test version that was just published. The one before it is what is installed. */
const RELEASE = process.env.E2E_RELEASE ?? ''
const IS_TEST = RELEASE.includes('-')

test.describe(() => {
  // As for everyone: the real key, the real files on GitHub, and the meetings in their usual place.
  test.use({ start: 'new', env: async ({}, use) => use({ MEETINGNOTES_DATA_DIR: undefined }) })

  test('the release before it finds the new one, updates itself, and the meeting is kept', async ({ app }) => {
    await updateFromInside(app as InstalledApp, RELEASE, RELEASE)
  })
})

browserTest(IS_TEST ? 'the download page does not give the test version' : 'the download page gives the new release', async ({ page }) => {
  // The page asks GitHub for the newest release. Without a key GitHub answers only so many times an hour, and the
  // machines of GitHub share an address.
  await page.route('https://api.github.com/**', (route) =>
    route.continue({ headers: { ...route.request().headers(), authorization: `Bearer ${process.env.GH_TOKEN}` } }),
  )
  await page.goto('https://miapb.github.io/afterwords/')
  if (IS_TEST) {
    await expectPage(page.locator('[data-release]')).toContainText(/Version \d+\.\d+\.\d+,/)
    return expectPage(await page.locator('[data-download]').first().getAttribute('href')).not.toContain(RELEASE)
  }
  await expectPage(page.locator('[data-release]')).toContainText(`Version ${RELEASE},`)
  const buttons = await page.locator('[data-download]').all()
  expectPage(buttons.length).toBeGreaterThan(0)
  for (const button of buttons)
    await expectPage(button).toHaveAttribute('href', new RegExp(`/v${RELEASE.replaceAll('.', '\\.')}/AfterWords_.*-setup\\.exe$`))
})

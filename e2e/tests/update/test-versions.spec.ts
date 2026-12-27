import { expect } from '../../rig/app.ts'
import type { InstalledApp } from '../../rig/installed-app.ts'
import { TEST_VERSION } from '../../rig/update-offer.ts'
import { choice, named, updateFromInside } from './from-inside.ts'
import { test, THIS_VERSION } from './offered.ts'

test.use({ offered: TEST_VERSION })

test('a test version comes only to an app where the person chose test versions', async ({ app, offer }) => {
  const ready = app.page.getByText(`${named(TEST_VERSION)} is ready to install.`)
  const nothing = app.page.getByText(`AfterWords ${THIS_VERSION} is the latest version.`)
  await app.api('PATCH', '/engines/openai', { base_url: app.summaries.url, model: 'invented' })
  await app.api('POST', '/setup', { default_engine: 'openai' })
  await app.page.reload()
  await app.go('/settings/updates')

  await expect(choice(app)).not.toBeChecked()
  await app.page.getByRole('button', { name: 'Check for updates' }).click()
  await expect(nothing).toBeVisible({ timeout: 40_000 })
  expect(offer.looksForTests, 'a look for test versions that nobody asked for').toBe(0)

  await choice(app).click()
  await expect(ready).toBeVisible({ timeout: 40_000 })

  await choice(app).click()
  await expect(ready).toBeHidden()
  const looks = offer.looksForTests
  await app.page.getByRole('button', { name: 'Check for updates' }).click()
  await expect(nothing).toBeVisible({ timeout: 40_000 })
  expect(offer.looksForTests, 'a look after the choice was turned off').toBe(looks)

  await updateFromInside(app as InstalledApp, TEST_VERSION, THIS_VERSION)
  expect(offer.downloads).toBe(1)
  await app.go('/settings/updates')
  await expect(choice(app), 'the choice after the update').toBeChecked()
})

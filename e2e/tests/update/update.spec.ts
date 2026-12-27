import { expect } from '../../rig/app.ts'
import { installedVersion, type InstalledApp } from '../../rig/installed-app.ts'
import { trustsReleases, VERSION } from '../../rig/update-offer.ts'
import { takeUpdate, updateFromInside } from './from-inside.ts'
import { test, THIS_VERSION } from './offered.ts'

/** What Windows calls the only button of a message. */
const OK = '2'

test('the last release updates itself to this version, which refuses an update with a strange signature', async ({ app, offer }) => {
  const installed = app as InstalledApp
  expect(trustsReleases()).toBe(false)
  await updateFromInside(installed, VERSION, THIS_VERSION)
  expect(offer.downloads).toBe(1)

  // The new program has the key of the real releases again, and the offer is not signed with that one.
  expect(trustsReleases(), 'the new program').toBe(true)
  await installed.restart()
  await takeUpdate(app, VERSION)
  await expect.poll(() => installed.desktop('question'), { timeout: 60_000 }).toContain('refused because its signature does not match')
  installed.desktop('answer', OK)
  await expect.poll(() => installed.desktop('question'), { timeout: 20_000 }).toBe('')
  // The window showed a download, and offers the update again now that it was given up.
  await expect(app.page.locator('#updates').getByRole('button', { name: 'Restart and update' })).toBeVisible()
  await expect(app.page.getByRole('progressbar', { name: 'Download of the update' })).toHaveCount(0)
  expect(offer.downloads).toBe(2)
  expect(installedVersion()).toBe(THIS_VERSION)
})

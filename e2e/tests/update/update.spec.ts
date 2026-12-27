import { mkdirSync } from 'node:fs'
import { basename, resolve } from 'node:path'
import { expect, test as base } from '../../rig/app.ts'
import { installedVersion, type InstalledApp } from '../../rig/installed-app.ts'
import { offerUpdate, trustsReleases, VERSION } from '../../rig/update-offer.ts'
import { takeUpdate, updateFromInside } from './from-inside.ts'

/** The installer of this version. The last release is what is installed. */
const SETUP = resolve(process.env.E2E_UPDATE ?? '')
const THIS_VERSION = /_([\d.]+)_/.exec(basename(SETUP))?.[1] ?? ''
/** What Windows calls the only button of a message. */
const OK = '2'

const test = base.extend<{ offer: Awaited<ReturnType<typeof offerUpdate>> }>({
  offer: async ({}, use, testInfo) => {
    const folder = testInfo.outputPath('offer')
    mkdirSync(folder, { recursive: true })
    const offer = await offerUpdate(SETUP, folder)
    await use(offer)
    offer.stop()
  },
  // The installer opens the new app without what the test told the old one, so the meetings are where they are
  // for everyone.
  env: async ({ offer }, use) => use({ ...offer.env, MEETINGNOTES_DATA_DIR: undefined }),
  start: 'new',
})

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

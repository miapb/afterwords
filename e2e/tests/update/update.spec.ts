import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, type App } from '../../rig/app.ts'
import { installedVersion, OWN, type InstalledApp } from '../../rig/installed-app.ts'
import { trustsReleases, VERSION } from '../../rig/update-offer.ts'
import { takeUpdate, updateFromInside } from './from-inside.ts'
import { test, THIS_VERSION } from './offered.ts'

/** What Windows calls the only button of a message. */
const OK = '2'

const DATA = join(process.env.LOCALAPPDATA ?? '', 'MeetingNotes')
/** Only the deleted meeting has this word. */
const GONE = 'kvitrefjellet'

/** Writes, looks at, searches for and deletes a meeting, as a person does. */
async function deleteOne(app: App) {
  const { id } = await app.api<{ id: number }>('POST', '/meetings', { title: `Trip to ${GONE}` })
  await app.api('PUT', `/meetings/${id}/note`, { body_markdown: `The bus to ${GONE} leaves at nine.` })
  await app.go(`/meetings/${id}`)
  await expect(app.page.getByRole('main').getByText(GONE).first()).toBeVisible()
  await app.go(`/?q=${GONE}`)
  await expect(app.page.getByRole('list', { name: 'Search results' }).getByText(GONE).first()).toBeVisible()
  await app.api('DELETE', `/meetings/${id}`)
  await app.go('/')
}

/** The files of the app that have the word, without the copies of the database that it makes on purpose. */
function filesWith(word: string) {
  return [DATA, OWN].flatMap((folder) =>
    readdirSync(folder, { recursive: true, withFileTypes: true })
      .filter((entry) => entry.isFile() && entry.parentPath !== join(DATA, 'backups'))
      .map((entry) => join(entry.parentPath, entry.name))
      .filter((file) => readFileSync(file).toString('latin1').toLowerCase().includes(word)),
  )
}

test('the last release updates itself to this version, which refuses an update with a strange signature', async ({ app, offer }) => {
  const installed = app as InstalledApp
  expect(trustsReleases()).toBe(false)
  await app.api('PATCH', '/engines/openai', { base_url: app.summaries.url, model: 'invented' })
  await app.api('POST', '/setup', { default_engine: 'openai' })
  await app.page.reload()
  await deleteOne(app)
  await updateFromInside(installed, VERSION, THIS_VERSION)
  expect(offer.downloads).toBe(1)

  await installed.quit()
  // The web view ends a moment after its app, and holds some of its files until then.
  await expect(() => expect(filesWith(GONE), 'files that still have the deleted meeting').toEqual([])).toPass({ timeout: 30_000 })
  await installed.open()

  // The new program has the key of the real releases again, and the offer is not signed with that one.
  expect(trustsReleases(), 'the new program').toBe(true)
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

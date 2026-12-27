import { closeSync, mkdirSync, openSync, writeFileSync, writeSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type App } from '../../rig/app.ts'

const title = async (app: App) => (await app.api<{ meeting: { title: string } }>('GET', '/meetings/1')).meeting.title

async function backUp(app: App) {
  app.picks = join(app.folder, 'backups')
  mkdirSync(app.picks)
  await app.go('/settings/backup')
  await app.page.getByRole('button', { name: 'Choose folder' }).first().click()
  await expect(app.page.getByRole('textbox', { name: 'Backup folder' })).toHaveValue(app.picks)
  await app.page.getByRole('button', { name: 'Back up now' }).first().click()
  await expect.poll(async () => {
    const { running, last } = await app.api<{ running: unknown; last: unknown }>('GET', '/backup')
    return !running && Boolean(last)
  }, { timeout: 30_000 }).toBe(true)
}

test('a backup is made, restored and undone from Settings', async ({ app }) => {
  const { page } = app
  await backUp(app)
  await app.api('PATCH', '/meetings/1', { title: 'Changed after the backup' })

  await page.locator('#backup').getByRole('button', { name: /^Restore/ }).first().click()
  // The page loads anew once the service is back.
  const loaded = page.waitForEvent('load', { timeout: 30_000 })
  await page.getByRole('dialog').getByRole('button', { name: 'Restore', exact: true }).click()
  await loaded
  // The page can load before the restarted service accepts connections.
  await expect.poll(async () => {
    try {
      return await title(app)
    } catch (error) {
      if (error instanceof TypeError && (error.cause as NodeJS.ErrnoException)?.code === 'ECONNREFUSED') return null
      throw error
    }
  }, { timeout: 30_000 }).toBe('Bakery opening plan')

  await app.go('/settings/backup')
  await page.getByRole('button', { name: 'Undo the restore' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Restore', exact: true }).click()
  await expect.poll(() => title(app).catch(() => ''), { timeout: 30_000 }).toBe('Changed after the backup')
})

test('a damaged database opens the recovery screen, and a backup brings the meetings back', async ({ app }) => {
  await backUp(app)
  await app.restart(() => {
    const database = join(app.data, 'meetingnotes.db')
    const file = openSync(database, 'r+')
    writeSync(file, Buffer.alloc(8192, 0x55), 0, 8192, 0)
    closeSync(file)
    for (const rest of ['-wal', '-shm']) writeFileSync(database + rest, '')
  })
  const { page } = app
  await expect(page.getByText('Your meetings could not be opened')).toBeVisible()
  await page.getByRole('main').getByRole('button', { name: /^Restore/ }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: 'Restore', exact: true }).click()
  await expect(page.locator('#sidebar').getByText('Settings', { exact: true })).toBeVisible({ timeout: 30_000 })
  expect(await title(app)).toBe('Bakery opening plan')
  expect(await app.api<unknown[]>('GET', '/meetings')).toHaveLength(12)
})

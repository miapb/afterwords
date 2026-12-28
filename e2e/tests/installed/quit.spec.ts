import { mkdirSync, readdirSync, rmSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import type { Page } from '@playwright/test'
import { powershell, type InstalledApp } from '../../rig/installed-app.ts'
import { judgeTrack } from '../../rig/judge.ts'
import { expect, finished, mix, startRecording, test, written } from '../recordings/record.ts'

const [YES, NO] = ['6', '7']
const NOTE = 'Typed just before Quit: blåbær'
const EDITED = 'The oven is late, and the blåbær too.'
const wait = (seconds: number) => new Promise((resolve) => setTimeout(resolve, seconds * 1000))

/** What is typed is also saved when nobody types for a moment. Held back here, so that Quit has to do it. */
const holdBackSaving = (page: Page) =>
  page.evaluate(() => {
    const later = window.setTimeout
    window.setTimeout = ((run: () => void, ms = 0) => later(run, ms < 500 ? ms : 1e9)) as typeof setTimeout
  })
const openQuestion = (app: InstalledApp, words: string) => expect.poll(() => app.desktop('question'), { timeout: 20_000 }).toContain(words)

test.describe('with meetings', () => {
  test.use({ start: 'meetings' })

  test('Quit in the tray menu saves what was typed a moment before', async ({ app }) => {
    const installed = app as InstalledApp
    await app.go('/meetings/2')
    await app.page.getByRole('button', { name: 'Notes', exact: true }).click()
    await holdBackSaving(app.page)
    await app.page.getByRole('textbox', { name: 'Your notes' }).fill(NOTE)
    await wait(2)
    expect((await app.api<{ note: string }>('GET', '/meetings/2')).note).not.toBe(NOTE)
    installed.desktop('tray-quit')
    await installed.ended()
    expect(app.log).toContain('service stopped cleanly')
    await installed.open()
    expect((await app.api<{ note: string }>('GET', '/meetings/2')).note).toBe(NOTE)
  })

  test('Quit saves a summary that is being edited, and asks first when it cannot be saved', async ({ app }) => {
    const installed = app as InstalledApp
    const summary = async () => (await app.api<{ summary: { id: number; body_markdown: string } }>('GET', '/meetings/1')).summary
    const field = () => app.page.getByRole('textbox', { name: 'Summary text' })
    const edit = async () => {
      await app.go('/meetings/1')
      await app.page.getByRole('button', { name: 'Edit the summary' }).click()
    }
    await edit()
    const { id } = await summary()
    // A newer version comes while the field is open, so what is typed there can't be saved.
    await app.api('POST', '/meetings/1/summaries', {})
    await expect.poll(async () => (await summary()).id, { timeout: 30_000 }).not.toBe(id)
    await field().fill(EDITED)
    installed.desktop('tray-quit')
    await openQuestion(installed, 'could not be saved')
    installed.desktop('answer', NO)
    await expect(field()).toHaveValue(EDITED)
    await expect(app.page.getByText('Your text is kept here')).toBeVisible()
    await field().press('Escape')
    await expect(field()).toBeHidden()

    await edit()
    await holdBackSaving(app.page)
    await field().fill(EDITED)
    await wait(2)
    expect((await summary()).body_markdown).not.toBe(EDITED)
    installed.desktop('tray-quit')
    await installed.ended()
    await installed.open()
    expect((await summary()).body_markdown).toBe(EDITED)
  })

  test('Quit during a backup asks first; No goes on with it, and Yes keeps nothing of it', async ({ app }) => {
    const installed = app as InstalledApp
    const [audio, folder] = [join(app.data, 'audio'), join(app.folder, 'backups')]
    mkdirSync(folder)
    await app.api('PUT', '/backup/folder', { folder })
    const backup = () => app.api<{ running: object | null; last: object | null }>('GET', '/backup')
    const quitDuringBackup = async () => {
      await app.api('POST', '/backup')
      installed.desktop('tray-quit')
      await openQuestion(installed, 'A backup is being made.')
    }
    try {
      // So much that a backup takes longer than to answer, in many files: it stops before the next one.
      const files = Array.from({ length: 16 }, (_, i) => join(audio, String(1 + (i >> 1)), i % 2 ? 'system.wav' : 'mic.wav'))
      for (const file of files) mkdirSync(dirname(file), { recursive: true })
      powershell(files.map((file) => `fsutil file createnew '${file}' ${256 * 1024 ** 2}`).join('; '))

      await quitDuringBackup()
      installed.desktop('answer', NO)
      await expect.poll(async () => (await backup()).running, { timeout: 180_000 }).toBeNull()
      const { last } = await backup()
      expect(last).not.toBeNull()
      const kept = readdirSync(folder)
      expect(kept).toHaveLength(1)

      await quitDuringBackup()
      installed.desktop('answer', YES)
      await installed.ended()
      expect(app.log).toContain('service stopped cleanly')
      expect(readdirSync(folder)).toEqual(kept)
      await installed.open()
      expect((await backup()).last).toEqual(last)
    } finally {
      for (const large of [audio, folder]) rmSync(large, { recursive: true, force: true, maxRetries: 10, retryDelay: 1000 })
    }
  })
})

test('Quit during a recording asks first; No goes on, and Yes keeps what was recorded', async ({ app, sound }) => {
  const installed = app as InstalledApp
  const { said, mic, system } = mix(app, 'call')
  const question = () => openQuestion(installed, 'A recording is running.')
  const id = await startRecording(app)
  const playing = await sound.play(mic, system)
  installed.desktop('tray-quit')
  await question()
  installed.desktop('answer', NO)
  await expect.poll(() => installed.desktop('question'), { timeout: 20_000 }).toBe('')
  await wait(said[3]!.end - (Date.now() - playing.started) / 1000)
  expect((await app.api<{ active: boolean }>('GET', '/recording/status')).active).toBe(true)
  installed.desktop('tray-quit')
  await question()
  installed.desktop('answer', YES)
  await installed.ended()
  playing.stop()

  await installed.open()
  await finished(app, id)
  const lines = await written(app, id)
  for (const track of ['mic', 'system'] as const) expect(judgeTrack(track, said.slice(0, 4), lines).lost, track).toBeLessThan(0.15)
})

test('Quit during a recording that cannot be finished says so, and the next start finishes it', async ({ app }) => {
  const installed = app as InstalledApp
  const id = await startRecording(app)
  await wait(5)
  // Someone else writes in the database, so the end of the recording can't be saved, as on a full disk.
  const other = new DatabaseSync(join(app.data, 'meetingnotes.db'), { timeout: 5000 })
  other.exec('BEGIN IMMEDIATE')
  try {
    installed.desktop('tray-quit')
    await openQuestion(installed, 'A recording is running.')
    installed.desktop('answer', YES)
    await openQuestion(installed, 'could not be finished.')
    installed.desktop('answer', YES)
    await installed.ended()
  } finally {
    other.close()
  }
  await installed.open()
  await finished(app, id)
})

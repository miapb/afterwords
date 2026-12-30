import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

const shell = vi.hoisted(() => ({ canPickFolder: vi.fn(() => false), pickFolder: vi.fn<(start: string | null) => Promise<string | null>>() }))
vi.mock('../shell/shell', async (original) => ({ ...(await original<typeof import('../shell/shell')>()), ...shell }))

const gone = { has_audio: false, audio_deleted_at: '2026-03-02T09:00:00Z' }

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
  shell.canPickFolder.mockReset().mockReturnValue(false)
  shell.pickFolder.mockReset()
})

/** The page of an English meeting whose sound is still kept, unless `change` says otherwise. */
function renderMeeting(change: Partial<typeof gone> & { series_id?: number | null } = {}, prepare?: (db: ReturnType<typeof createMockServer>['db']) => unknown) {
  const { server, db } = createMockServer('default')
  const meeting = db.meetings.find((m) => m.id === 1)
  if (!meeting) throw new Error('no meeting')
  Object.assign(meeting, change)
  prepare?.(db)
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  window.location.hash = '#/meetings/1'
  const client = createQueryClient()
  const view = render(
    <Providers client={client}>
      <App />
    </Providers>,
  )
  stop = () => {
    view.unmount()
    client.clear()
    server.close()
  }
  const lastJob = () => db.jobs.filter((j) => j.meeting_id === 1).at(-1)
  return { db, server, meeting, lastJob, user: userEvent.setup() }
}

const languageButton = () => screen.findByRole('button', { name: 'English', description: 'Change the language' })

describe("changing a meeting's language", () => {
  it('transcribes the meeting again in the language that was picked', async () => {
    const { user, lastJob } = renderMeeting()
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    const start = within(dialog).getByRole('button', { name: 'Transcribe again' })
    expect(start).toBeDisabled()

    const select = within(dialog).getByRole('combobox', { name: 'Language spoken' })
    // Those of the person's other meetings come first; the one it has now is no choice.
    const usual = await within(dialog).findByRole('group', { name: 'In your other meetings' })
    expect(within(usual).getByRole('option', { name: 'Norwegian' })).toBeInTheDocument()
    expect(within(dialog).queryByRole('option', { name: 'English' })).not.toBeInTheDocument()
    await user.selectOptions(select, 'Norwegian')
    await user.click(start)

    await waitFor(() => expect(lastJob()).toMatchObject({ kind: 'redo', language: 'no', step: 'transcribe' }))
    expect(await screen.findByText(/Transcribing again in Norwegian, step 1 of 5/)).toBeInTheDocument()
    // The button is gone meanwhile, so the keyboard goes on from what is said in its place.
    const state = document.getElementById('meeting-state')
    expect(state).toHaveTextContent(/Transcribing again in Norwegian/)
    await waitFor(() => expect(state).toHaveFocus())
    expect(dialog).not.toHaveAttribute('open')
  })

  it('says before it starts what is written again, what stays and who gets the text', async () => {
    const { user } = renderMeeting()
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    expect(within(dialog).getByText('Written again').nextSibling).toHaveTextContent(/transcript, the summary, .* a title that the app wrote/)
    expect(within(dialog).getByText('Stays').nextSibling).toHaveTextContent(/Your notes, the tags, a title you typed/)
    expect(await within(dialog).findByText(/The transcript and your notes are sent to .* to write the summary/)).toBeInTheDocument()
  })

  it('says when the summary cannot be written now, and where to mend that', async () => {
    const { db, user } = renderMeeting()
    db.engines.keyRefused.claude_api = true
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    expect(await within(dialog).findByText(/The new summary cannot be written now\. The key was refused\./)).toBeInTheDocument()
    await within(dialog).findByRole('option', { name: 'Norwegian' })
    await user.selectOptions(within(dialog).getByRole('combobox'), 'Norwegian')
    // The recording is kept for a short time only, so the transcript need not wait for the key.
    expect(within(dialog).getByRole('button', { name: 'Transcribe again' })).toBeEnabled()
    await user.click(within(dialog).getByRole('button', { name: 'Set up in Settings' }))
    expect(dialog).not.toHaveAttribute('open')
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeInTheDocument()
  })

  it('says that a key from outside the app has to be chosen first', async () => {
    const { db, user } = renderMeeting()
    Object.assign(db.engines.claudeApi, { keySet: false, keyFromEnv: true })
    db.engines.setupDone = false
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    expect(await within(dialog).findByText(/The new summary cannot be written now\. The key in ANTHROPIC_API_KEY is not used/)).toBeInTheDocument()
  })

  it.each([
    ['in a series', 1, true],
    ['without a series', null, false],
  ])('says what stays in the logs of a meeting %s', async (_, series_id, said) => {
    const { user } = renderMeeting({ series_id })
    await user.click(await languageButton())
    const stays = within(screen.getByRole('dialog', { name: 'Change the language' })).getByText('Stays').nextSibling as HTMLElement
    expect(within(stays).queryByText(/in the decision log or the standup log stays/) !== null).toBe(said)
  })

  it('is in the menu too, and gives the focus back', async () => {
    const { user, lastJob } = renderMeeting()
    await languageButton()
    const more = screen.getByRole('button', { name: 'More actions' })
    await user.click(more)
    await user.click(screen.getByRole('menuitem', { name: 'Change language' }))
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(more).toHaveFocus()
    expect(lastJob()?.language).toBeFalsy()
  })

  it('keeps the meeting as it was when it is stopped', async () => {
    const { user, meeting, lastJob } = renderMeeting()
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    await within(dialog).findByRole('option', { name: 'Norwegian' })
    await user.selectOptions(within(dialog).getByRole('combobox'), 'Norwegian')
    await user.click(within(dialog).getByRole('button', { name: 'Transcribe again' }))
    await user.click(await screen.findByRole('button', { name: 'Stop transcribing' }))
    expect(await languageButton()).toBeInTheDocument()
    expect(meeting).toMatchObject({ status: 'done', language: 'en' })
    expect(lastJob()?.state).toBe('done')
    expect(screen.queryByText(/Transcription stopped/)).not.toBeInTheDocument()
  })

  it('says why it could not start, and stays open', async () => {
    const { user, server } = renderMeeting()
    server.use(
      http.post('*/meetings/:id/transcribe-again', () => HttpResponse.json({ detail: 'The audio was deleted.' }, { status: 409 })),
    )
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    await within(dialog).findByRole('option', { name: 'Norwegian' })
    await user.selectOptions(within(dialog).getByRole('combobox'), 'Norwegian')
    await user.click(within(dialog).getByRole('button', { name: 'Transcribe again' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Not started: The audio was deleted.')
  })

  it('says that the recording is gone, and what can still be done', async () => {
    const { user, db } = renderMeeting(gone)
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    expect(dialog).toHaveTextContent(/AfterWords needs the recording, and that was deleted on/)
    expect(await within(dialog).findByText(`No backup in ${db.backup.folder} has it.`)).toBeInTheDocument()
    expect(dialog).toHaveTextContent(/correct the summary by hand/)
    expect(within(dialog).queryByRole('button', { name: 'Transcribe again' })).not.toBeInTheDocument()
    expect(within(dialog).queryByRole('combobox')).not.toBeInTheDocument()
  })

  it('gets the recording back from a backup that still has it', async () => {
    const { user, lastJob, server } = renderMeeting(gone, (db) => db.backup.sound.push(1))
    let answer: (() => void) | undefined
    server.use(http.get('*/meetings/:id/sound-in-backups', () => new Promise<undefined>((resolve) => (answer = () => resolve(undefined))), { once: true }))
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    const close = within(dialog).getByRole('button', { name: 'Close' })
    close.focus()
    const status = within(dialog).getByRole('status')
    expect(status).toHaveTextContent('Looking for it in your backups…')
    await waitFor(() => expect(answer).toBeDefined())
    answer?.()
    await waitFor(() => expect(status).toHaveTextContent(/^Your backup of .* still has it \(68\.2 MB\)\. Only this recording is copied back/))
    // The same button, with the focus kept.
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toHaveFocus()
    expect(dialog).toHaveTextContent(/The recording is deleted again after 24 hours/)
    expect(dialog).not.toHaveTextContent(/correct the summary by hand/)

    await within(dialog).findByRole('option', { name: 'Norwegian' })
    await user.selectOptions(within(dialog).getByRole('combobox'), 'Norwegian')
    await user.click(within(dialog).getByRole('button', { name: 'Transcribe again' }))
    await waitFor(() => expect(lastJob()).toMatchObject({ kind: 'redo', language: 'no', from_backup: true }))
    expect(await screen.findByText(/Transcribing again in Norwegian/)).toBeInTheDocument()
  })

  it('looks in another folder', async () => {
    shell.canPickFolder.mockReturnValue(true)
    shell.pickFolder.mockResolvedValue('E:\\old backups')
    const { user, db, lastJob } = renderMeeting(gone)
    const before = db.backup.folder
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    const look = await within(dialog).findByRole('button', { name: 'Look in another folder' })
    await user.click(look)
    expect(shell.pickFolder).toHaveBeenCalledWith(before)
    expect(await within(dialog).findByText(/still has it/)).toBeInTheDocument()
    expect(look).toHaveFocus()
    await within(dialog).findByRole('option', { name: 'Norwegian' })
    await user.selectOptions(within(dialog).getByRole('combobox'), 'Norwegian')
    await user.click(within(dialog).getByRole('button', { name: 'Transcribe again' }))
    await waitFor(() => expect(lastJob()).toMatchObject({ language: 'no', from_backup: true }))
    // Where backups go is not changed by it.
    expect(db.backup.folder).toBe(before)
  })

  it.each([
    ['a folder that is not there', 'D:\\unplugged', /The backup folder does not exist\. Connect its drive/, 'Look in another folder'],
    ['no backup folder', '', /No backup folder is chosen/, 'Choose folder'],
  ])('says so when there is %s', async (_, folder, text, button) => {
    shell.canPickFolder.mockReturnValue(true)
    const { user } = renderMeeting(gone, (db) => (db.backup.folder = folder))
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    expect(await within(dialog).findByText(text)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: button })).toBeInTheDocument()
  })

  it('says so when the backups could not be looked through', async () => {
    const { user, server } = renderMeeting(gone)
    server.use(http.get('*/meetings/:id/sound-in-backups', () => HttpResponse.json({ detail: 'The drive is busy.' }, { status: 503 })))
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Your backups could not be looked through: The drive is busy.')
    expect(within(dialog).queryByRole('button', { name: 'Transcribe again' })).not.toBeInTheDocument()
  })

  it('shows why the recording could not be copied back, and tries it again', async () => {
    const { user, db, lastJob } = renderMeeting(gone)
    const first = lastJob()
    if (!first) throw new Error('no job')
    const error = 'SoundBackError: The recording could not be copied back from the backup: the disk is full.'
    db.jobs.push({ ...first, id: 900, kind: 'redo', language: 'no', from_backup: true, step: 'transcribe', step_index: 0, state: 'failed', error })
    const status = await screen.findByRole('region', { name: 'Status' })
    expect(status).toHaveTextContent('could not be transcribed again in Norwegian: The recording could not be copied back from the backup: the disk is full.')
    expect(status).not.toHaveTextContent('SoundBackError')
    await user.click(within(status).getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(lastJob()).toMatchObject({ kind: 'redo', language: 'no', from_backup: true, step: 'transcribe', state: 'running' }))
  })

  it('lets the person pick another engine when only the new summary failed', async () => {
    const { user, db, lastJob } = renderMeeting()
    const first = lastJob()
    if (!first) throw new Error('no job')
    db.engines.ollamaRunning = true
    db.jobs.push({ ...first, id: 900, kind: 'redo', language: 'no', step: 'summarize', step_index: 3, state: 'failed', error: 'The key was refused.' })
    const status = await screen.findByRole('region', { name: 'Status' })
    expect(status).toHaveTextContent('The summary could not be written: The key was refused.')
    await user.click(within(status).getByRole('button', { name: /^Engine for the new try/ }))
    await user.click(await screen.findByRole('menuitemradio', { name: /Ollama/ }))
    await user.click(within(status).getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(lastJob()).toMatchObject({ kind: 'redo', step: 'summarize', engine: 'ollama' }))
  })

  it('says that a new transcription failed, and tries it again', async () => {
    const { user, db, lastJob } = renderMeeting()
    const first = lastJob()
    if (!first) throw new Error('no job')
    db.jobs.push({ ...first, id: 900, kind: 'redo', language: 'no', step: 'transcribe', step_index: 0, state: 'failed', error: 'The speech model could not be loaded.' })
    const status = await screen.findByRole('region', { name: 'Status' })
    expect(status).toHaveTextContent(
      'This meeting could not be transcribed again in Norwegian: The speech model could not be loaded. The transcript and the summary you had are still here.',
    )
    expect(await languageButton()).toBeInTheDocument()
    await user.click(within(status).getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(lastJob()).toMatchObject({ kind: 'redo', language: 'no', step: 'transcribe', state: 'running' }))
  })
})

describe('a meeting with two languages', () => {
  const note = /^Part of this meeting seems to be in/

  it('says so on its page, and turns round when it is written in the other one', async () => {
    const { user } = renderMeeting({}, (db) => Object.assign(db.meetings.find((m) => m.id === 1) ?? {}, { second_language: 'no' }))
    expect(await screen.findByText(note)).toHaveTextContent(
      'Part of this meeting seems to be in Norwegian. All of it is written in English, so that part can have mistakes.',
    )
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'Change the language' })
    await user.selectOptions(within(dialog).getByRole('combobox'), 'Norwegian')
    await user.click(within(dialog).getByRole('button', { name: 'Transcribe again' }))
    // Not while the words are being written.
    await waitFor(() => expect(screen.queryByText(note)).toBeNull())
    await waitFor(() => expect(screen.getByText(note)).toHaveTextContent('seems to be in English. All of it is written in Norwegian'), {
      timeout: 8000,
    })
  }, 15_000)

  it('is not said about other meetings', async () => {
    renderMeeting()
    await languageButton()
    expect(screen.queryByText(note)).toBeNull()
  })
})

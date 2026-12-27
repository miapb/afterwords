import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

/** The page of an English meeting whose sound is still kept, unless `change` says otherwise. */
function renderMeeting(change: { has_audio?: boolean; audio_deleted_at?: string; series_id?: number | null } = {}) {
  const { server, db } = createMockServer('default')
  const meeting = db.meetings.find((m) => m.id === 1)
  if (!meeting) throw new Error('no meeting')
  Object.assign(meeting, change)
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
    expect(within(dialog).getByText('Written again').nextSibling).toHaveTextContent(/transcript, the summary/)
    expect(within(dialog).getByText('Stays').nextSibling).toHaveTextContent(/Your notes, the title and tags/)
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
    const { user } = renderMeeting({ has_audio: false, audio_deleted_at: '2026-03-02T09:00:00Z' })
    await user.click(await languageButton())
    const dialog = screen.getByRole('dialog', { name: 'The language can no longer be changed' })
    expect(dialog).toHaveTextContent(/AfterWords needs the recording, and that was deleted on/)
    expect(dialog).toHaveTextContent(/correct the summary by hand/)
    expect(within(dialog).queryByRole('button', { name: 'Transcribe again' })).not.toBeInTheDocument()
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

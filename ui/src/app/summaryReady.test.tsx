import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import type { Job } from '../api/types'
import type { MockDb } from '../mocks/data'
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

function renderApp(hash: string) {
  const { server, db } = createMockServer('default')
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  window.location.hash = hash
  const client = createQueryClient()
  const view = render(
    <Providers client={client}>
      <App />
    </Providers>,
  )
  const said = listen(view.container)
  stop = () => {
    said.stop()
    view.unmount()
    client.clear()
    server.close()
  }
  return { db, said: said.texts, user: userEvent.setup() }
}

/** Every text the live regions got about the work on the meeting, in order: a screen reader reads each of them out. */
function listen(container: HTMLElement) {
  const texts: string[] = []
  const observer = new MutationObserver((changes) => {
    for (const { target } of changes) {
      const element = target instanceof Element ? target : target.parentElement
      const text = element?.closest('[role="status"], [role="alert"], [aria-live]')?.textContent ?? ''
      if (/summary|processing|transcri|labels/i.test(text)) texts.push(text)
    }
  })
  observer.observe(container, { subtree: true, childList: true, characterData: true })
  return { texts, stop: () => observer.disconnect() }
}

/** The service is through with the meeting's latest job. */
function finish(db: MockDb, meetingId: number, end: { summary?: boolean; error?: string; step?: string; stopped?: boolean }) {
  const job = db.jobs.filter((j) => j.meeting_id === meetingId).at(-1)
  const meeting = db.meetings.find((m) => m.id === meetingId)
  const example = db.summaries.find((s) => s.meeting_id === 1)
  if (!job || !meeting || !example) throw new Error('no job')
  const failed = end.error != null
  Object.assign(job, { state: failed ? 'failed' : 'done', error: end.error ?? null, step: end.step ?? job.step, stopped: end.stopped ?? false })
  meeting.status = failed ? 'failed' : 'done'
  if (end.summary) db.summaries.push({ ...example, id: 900 + db.summaries.length, meeting_id: meetingId, job_id: job.id })
  db.revision += 1
}

const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 1500)))
const processing = () => screen.findByRole('progressbar', { name: 'Processing progress' })

describe('what a screen reader is told when the work on the open meeting ends', () => {
  it('says once that the summary is ready', async () => {
    const { db, said } = renderApp('#/meetings/2')
    await processing()
    finish(db, 2, { summary: true })
    await waitFor(() => expect(said).toEqual(['The summary is ready.']))
    // Later news from the service does not repeat it.
    db.revision += 1
    await settle()
    expect(said).toEqual(['The summary is ready.'])
  })

  it('says that the transcription failed, and why', async () => {
    const { db, said } = renderApp('#/meetings/2')
    await processing()
    finish(db, 2, { error: 'EngineError: The speech model could not be loaded.', step: 'transcribe' })
    await waitFor(() => expect(said).toEqual(['Processing stopped at transcribing: The speech model could not be loaded.']))
  })

  it('says that the summary failed, and again after another try', async () => {
    const { db, said, user } = renderApp('#/meetings/2')
    await processing()
    const text = 'The summary could not be written: The key was refused.'
    finish(db, 2, { error: 'The key was refused.', step: 'summarize' })
    await waitFor(() => expect(said).toEqual([text]))
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    await processing()
    finish(db, 2, { error: 'The key was refused.', step: 'summarize' })
    await waitFor(() => expect(said).toEqual([text, text]))
  })

  it('says that there is no summary when nothing was said in the meeting', async () => {
    const { db, said } = renderApp('#/meetings/2')
    await processing()
    finish(db, 2, {})
    await waitFor(() => expect(said).toEqual(['Processing is done. This meeting has no summary.']))
  })

  it('says nothing about a transcription the person stopped', async () => {
    const { db, said } = renderApp('#/meetings/2')
    await processing()
    finish(db, 2, { error: 'Stopped.', step: 'transcribe', stopped: true })
    await screen.findByRole('button', { name: 'Transcribe now' })
    await settle()
    expect(said).toEqual([])
  })

  it('says nothing about a meeting that was done or had failed when it was opened', async () => {
    const { said } = renderApp('#/meetings/3')
    await screen.findByRole('region', { name: 'Status' })
    window.location.hash = '#/meetings/1'
    await screen.findByRole('heading', { name: 'Decisions' })
    await settle()
    expect(said).toEqual([])
  })

  describe('for a meeting that has a summary already', () => {
    /** Work on meeting 5 that is running when the page is opened. */
    async function workAgain(job: Partial<Job>) {
      const view = renderApp('#/meetings/5')
      const { db } = view
      const last = db.jobs.filter((j) => j.meeting_id === 5).at(-1)
      const meeting = db.meetings.find((m) => m.id === 5)
      if (!last || !meeting) throw new Error('no job')
      await screen.findByRole('region', { name: 'Summary' })
      db.jobs.push({ ...last, id: 990, state: 'running', ...job })
      meeting.status = 'processing'
      db.revision += 1
      await processing()
      return { ...view, meeting }
    }
    const ended = async () => {
      await waitFor(() => expect(screen.queryByRole('progressbar', { name: 'Processing progress' })).not.toBeInTheDocument())
      await settle()
    }

    it('says that the new summary is ready', async () => {
      const { db, said } = await workAgain({ kind: 'redo', step: 'summarize' })
      finish(db, 5, { summary: true })
      await waitFor(() => expect(said).toEqual(['The summary is ready.']))
    })

    it('does not call the old one ready when only speaker labels were added', async () => {
      const { db, said } = await workAgain({ kind: 'label', step: 'label' })
      finish(db, 5, {})
      await ended()
      expect(said).toEqual([])
    })

    it('does not call the old one ready when the person stopped a new transcription', async () => {
      const { db, said, meeting } = await workAgain({ kind: 'redo', step: 'transcribe', language: 'nb' })
      // As the service: the job goes, and the meeting is as it was.
      db.jobs = db.jobs.filter((j) => j.id !== 990)
      meeting.status = 'done'
      db.revision += 1
      await ended()
      expect(said).toEqual([])
    })

    it('says that a new transcription failed, also when the sound is gone', async () => {
      const { db, said, meeting } = await workAgain({ kind: 'redo', step: 'transcribe', language: 'nb' })
      Object.assign(meeting, { has_audio: false })
      finish(db, 5, { error: 'The recording could not be read.', step: 'transcribe' })
      await ended()
      expect(said).toEqual(['This meeting could not be transcribed again. The transcript and the summary you had are still here.'])
    })
  })
})

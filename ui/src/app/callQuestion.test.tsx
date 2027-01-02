import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { CallQuestion } from '../features/recording/CallQuestion'
import { recordingNotice } from '../lib/recordingNotice'
import { createMockServer } from '../mocks/node'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

beforeEach(() => localStorage.clear())
afterEach(() => {
  stop?.()
  stop = null
})

function renderQuestion(callId = 1, kind: 'record' | 'stop' = 'record') {
  const { server, db } = createMockServer('default')
  db.callQuestion = { kind, call_id: callId, program: 'Zoom' }
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  const client = createQueryClient()
  const user = userEvent.setup()
  const view = render(
    <Providers client={client}>
      <CallQuestion />
    </Providers>,
  )
  stop = () => {
    view.unmount()
    client.clear()
    server.close()
  }
  return { db, server, user }
}

describe('the question about a call', () => {
  it('says which program it is about, and records on yes', async () => {
    const { db, user } = renderQuestion()
    const question = await screen.findByRole('alertdialog', { name: 'Start recording with AfterWords?' })
    expect(question).toHaveAccessibleDescription('Zoom is using the microphone.')
    expect(document.body).toHaveFocus()
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await waitFor(() => expect(db.recording).not.toBeNull())
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    // Nothing was copied, so the page of the recording still reminds.
    expect(localStorage.getItem('meetingnotes.toldOthers')).toBeNull()
  })

  it('says which call the recording is of', async () => {
    const { db, server, user } = renderQuestion()
    const sent: unknown[] = []
    server.events.on('request:start', ({ request }) => {
      if (request.url.endsWith('/recording/start')) void request.clone().json().then((body) => sent.push(body))
    })
    const callId = db.callQuestion?.call_id
    await user.click(await screen.findByRole('button', { name: 'Start recording' }))
    await waitFor(() => expect(sent).toEqual([{ call_id: callId }]))
  })

  it.each([
    ['Not now', []],
    ['Never ask for Zoom', ['Zoom']],
  ])('goes away without recording on "%s"', async (name, leftAlone) => {
    const { db, user } = renderQuestion()
    await screen.findByRole('alertdialog')
    if (name !== 'Not now') await user.click(screen.getByRole('button', { name: 'More' }))
    await user.click(screen.getByRole('button', { name }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(db.recording).toBeNull()
    expect(db.settings.calls_left_alone).toEqual(leftAlone)
  })

  it('works with the keyboard alone, and Escape is not now', async () => {
    const { db, user } = renderQuestion()
    await screen.findByRole('alertdialog')
    await user.tab()
    expect(screen.getByRole('button', { name: 'Start recording' })).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(db.callQuestion).toBeNull())
    expect(db.recording).toBeNull()
  })

  it('keeps the rarer choices behind More, which Escape closes first', async () => {
    const { db, user } = renderQuestion()
    const more = await screen.findByRole('button', { name: 'More' })
    expect(screen.queryByRole('button', { name: 'Never ask for Zoom' })).toBeNull()
    more.focus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('button', { name: 'Copy recording notice' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Never ask for Zoom' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('button', { name: 'Never ask for Zoom' })).toBeNull()
    expect(more).toHaveFocus()
    expect(db.callQuestion).not.toBeNull()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(db.callQuestion).toBeNull())
  })

  it('copies the recording notice and stays', async () => {
    const { db, user } = renderQuestion()
    await user.click(await screen.findByRole('button', { name: 'More' }))
    await user.click(screen.getByRole('button', { name: 'Copy recording notice' }))
    expect(await screen.findByText('Copied. Paste it into the call chat.')).toBeInTheDocument()
    expect(await navigator.clipboard.readText()).toBe(recordingNotice(null))
    // The page of the recording then does not ask for it once more.
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await waitFor(() => expect(db.recording).not.toBeNull())
    await waitFor(() => expect(localStorage.getItem('meetingnotes.toldOthers')).toBe(String(db.recording?.meetingId)))
  })

  it('says why a recording could not start, and can be tried again', async () => {
    const { db, server, user } = renderQuestion()
    server.use(http.post('*/recording/start', () => HttpResponse.json({ detail: 'No microphone was found.' }, { status: 503 }), { once: true }))
    const record = await screen.findByRole('button', { name: 'Start recording' })
    await user.click(record)
    expect(await screen.findByText(/No microphone was found/)).toBeInTheDocument()
    await user.click(record)
    await waitFor(() => expect(db.recording).not.toBeNull())
  })
})

describe('the question about a call that is over', () => {
  function renderStop() {
    const view = renderQuestion(1, 'stop')
    view.db.recording = { meetingId: view.db.meetings[0]?.id ?? 0, state: 'recording', startedAt: Date.now(), pausedMs: 0, pausedAt: null }
    return view
  }

  it('says which call it is about, and stops on yes', async () => {
    const { server, user } = renderStop()
    let stopped = 0
    server.events.on('request:start', ({ request }) => {
      if (request.url.endsWith('/recording/stop')) stopped++
    })
    const question = await screen.findByRole('alertdialog', { name: 'Stop recording?' })
    expect(question).toHaveAccessibleDescription('The call in Zoom seems to be over.')
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(stopped).toBe(1)
  })

  it.each(['the button', 'Escape'])('goes on recording with %s', async (how) => {
    const { db, user } = renderStop()
    const keep = await screen.findByRole('button', { name: 'Keep recording' })
    if (how === 'Escape') {
      await user.tab()
      await user.keyboard('{Escape}')
    } else await user.click(keep)
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(db.recording).not.toBeNull()
  })

  it('says why it could not stop, and can be tried again', async () => {
    const { server, user } = renderStop()
    server.use(http.post('*/recording/stop', () => HttpResponse.json({ detail: 'The disk is full.' }, { status: 507 }), { once: true }))
    const stopButton = await screen.findByRole('button', { name: 'Stop recording' })
    await user.click(stopButton)
    expect(await screen.findByText(/The disk is full/)).toBeInTheDocument()
    await user.click(stopButton)
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
  })
})

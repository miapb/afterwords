import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { CallQuestion } from '../features/recording/CallQuestion'
import { RECORDING_NOTICE } from '../lib/recordingNotice'
import { createMockServer } from '../mocks/node'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

beforeEach(() => localStorage.clear())
afterEach(() => {
  stop?.()
  stop = null
})

function renderQuestion(callId = 1) {
  const { server, db } = createMockServer('default')
  db.callQuestion = { kind: 'record', call_id: callId, program: 'Zoom' }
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

const EXPLANATION = /AfterWords sees which program does, and hears nothing until you record/

describe('the question about a call', () => {
  it('says which program it is about, and records on yes', async () => {
    const { db, user } = renderQuestion()
    const question = await screen.findByRole('alertdialog', { name: 'Record this meeting?' })
    expect(question).toHaveAccessibleDescription(/^Zoom is using the microphone\./)
    expect(document.body).toHaveFocus()
    await user.click(screen.getByRole('button', { name: 'Record' }))
    await waitFor(() => expect(db.recording).not.toBeNull())
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
  })

  it.each([
    ['Not now', []],
    ['Never ask for Zoom', ['Zoom']],
  ])('goes away without recording on "%s"', async (name, leftAlone) => {
    const { db, user } = renderQuestion()
    await user.click(await screen.findByRole('button', { name }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(db.recording).toBeNull()
    expect(db.settings.calls_left_alone).toEqual(leftAlone)
  })

  it('works with the keyboard alone, and Escape is not now', async () => {
    const { db, user } = renderQuestion()
    await screen.findByRole('alertdialog')
    await user.tab()
    expect(screen.getByRole('button', { name: 'Record' })).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(db.callQuestion).toBeNull())
    expect(db.recording).toBeNull()
  })

  it('explains what the app looks at until somebody has answered once', async () => {
    const first = renderQuestion()
    expect(await screen.findByText(EXPLANATION)).toBeInTheDocument()
    await first.user.click(screen.getByRole('button', { name: 'Not now' }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    stop?.()
    renderQuestion(2)
    await screen.findByText(/Zoom is using the microphone/)
    expect(screen.queryByText(EXPLANATION)).toBeNull()
  })

  it('copies the recording notice and stays', async () => {
    const { user } = renderQuestion()
    await user.click(await screen.findByRole('button', { name: 'Copy recording notice' }))
    expect(await screen.findByText('Copied. Paste it into the call chat.')).toBeInTheDocument()
    expect(await navigator.clipboard.readText()).toBe(RECORDING_NOTICE)
    expect(screen.getByRole('button', { name: 'Record' })).toBeEnabled()
  })

  it('says why a recording could not start, and can be tried again', async () => {
    const { db, server, user } = renderQuestion()
    server.use(http.post('*/recording/start', () => HttpResponse.json({ detail: 'No microphone was found.' }, { status: 503 }), { once: true }))
    const record = await screen.findByRole('button', { name: 'Record' })
    await user.click(record)
    expect(await screen.findByText(/No microphone was found/)).toBeInTheDocument()
    await user.click(record)
    await waitFor(() => expect(db.recording).not.toBeNull())
  })
})

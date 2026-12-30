import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http } from 'msw'
import { resetClient } from '../api/client'
import { RecordingWidget } from '../features/recording/RecordingWidget'
import { createMockServer } from '../mocks/node'
import type { Scenario } from '../mocks/data'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

const shell = vi.hoisted(() => ({ open: vi.fn(() => Promise.resolve(undefined)), fit: vi.fn(() => Promise.resolve(undefined)) }))
vi.mock('../shell/shell', async (original) => ({ ...(await original<object>()), openMainWindow: shell.open, fitWidget: shell.fit }))

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  shell.open.mockClear()
  shell.fit.mockClear()
  vi.unstubAllGlobals()
})

function renderWidget(scenario: Scenario) {
  const { server, db } = createMockServer(scenario)
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  const client = createQueryClient()
  const view = render(
    <Providers client={client}>
      <RecordingWidget />
    </Providers>,
  )
  stop = () => {
    view.unmount()
    client.clear()
    server.close()
  }
  return { db, server, user: userEvent.setup() }
}

describe('the recording widget', () => {
  it('makes its window as large as the text in Windows makes the page, also when that changes', () => {
    vi.stubGlobal('devicePixelRatio', 1.5)
    renderWidget('recording')
    expect(shell.fit).toHaveBeenLastCalledWith(1.5)
    vi.stubGlobal('devicePixelRatio', 2.25)
    fireEvent(window, new Event('resize'))
    expect(shell.fit).toHaveBeenLastCalledWith(2.25)
  })

  it('shows the time, and pauses and resumes', async () => {
    const { db, user } = renderWidget('recording')
    expect(await screen.findByLabelText(/^Elapsed \d+:\d\d/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Pause recording' }))
    expect(await screen.findByLabelText(/^Paused at \d+:\d\d/)).toBeInTheDocument()
    expect(db.recording?.state).toBe('paused')

    await user.click(screen.getByRole('button', { name: 'Resume recording' }))
    expect(await screen.findByRole('button', { name: 'Pause recording' })).toBeEnabled()
    expect(db.recording?.state).toBe('recording')
  })

  it('keeps the focus on the button while the service is slow, and takes one press at a time', async () => {
    const { db, server, user } = renderWidget('recording')
    let presses = 0
    let answer = (): void => undefined
    const slow = new Promise<void>((resolve) => {
      answer = resolve
    })
    // Without an answer of its own, the mock service answers once this lets it.
    server.use(http.post('*/recording/pause', async () => {
      presses += 1
      await slow
    }))
    await screen.findByLabelText(/^Elapsed/)
    const button = screen.getByRole('button', { name: 'Pause recording' })
    button.focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(button).toHaveAttribute('aria-disabled', 'true'))
    // A disabled button would lose the focus in a browser.
    expect(button).toBeEnabled()
    await user.keyboard('{Enter}')
    answer()
    expect(await screen.findByRole('button', { name: 'Resume recording' })).toHaveFocus()
    expect(presses).toBe(1)
    await user.keyboard('{Enter}')
    await waitFor(() => expect(db.recording?.state).toBe('recording'))
  })

  it('waits for the new state too, before it takes another press', async () => {
    const { server, user } = renderWidget('recording')
    await screen.findByLabelText(/^Elapsed/)
    let presses = 0
    let answer = (): void => undefined
    const slow = new Promise<void>((resolve) => {
      answer = resolve
    })
    server.use(
      http.post('*/recording/pause', () => {
        presses += 1
      }),
      http.get('*/events/state', async () => {
        if (presses > 0) await slow
      }),
    )
    const button = screen.getByRole('button', { name: 'Pause recording' })
    await user.click(button)
    await waitFor(() => expect(presses).toBe(1))
    // Long enough for the answer to the press itself.
    await new Promise((resolve) => setTimeout(resolve, 100))
    await user.click(button)
    answer()
    expect(await screen.findByRole('button', { name: 'Resume recording' })).toBeEnabled()
    expect(presses).toBe(1)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('says when the recording is not being saved, and can still stop it', async () => {
    const { db } = renderWidget('recording')
    await screen.findByLabelText(/^Elapsed/)
    if (!db.recording) throw new Error('not recording')
    db.recording.saveProblem = 'disk_full'
    expect(await screen.findByRole('alert')).toHaveTextContent('Not saving: disk full')
    expect(screen.getByRole('button', { name: 'Stop' })).toBeEnabled()
  })

  it('says when it has stopped but the disk is full', async () => {
    const { db } = renderWidget('recording')
    await screen.findByLabelText(/^Elapsed/)
    if (!db.recording) throw new Error('not recording')
    db.recording.state = 'stopped'
    db.recording.saveProblem = 'disk_full'
    expect(await screen.findByRole('alert')).toHaveTextContent('Stopped, but the disk is full')
    expect(screen.getByRole('button', { name: 'Stop' })).toBeDisabled()
  })

  it('stops the recording', async () => {
    const { db, user } = renderWidget('recording')
    await screen.findByLabelText(/^Elapsed/)
    await user.click(screen.getByRole('button', { name: 'Stop' }))
    await waitFor(() => expect(db.recording).toBeNull())
    expect(await screen.findByRole('button', { name: 'Stop' })).toBeDisabled()
  })

  it('works the same when the PC loses its network', async () => {
    const { db, user } = renderWidget('recording')
    await screen.findByLabelText(/^Elapsed/)
    fireEvent(window, new Event('offline'))
    try {
      await user.click(screen.getByRole('button', { name: 'Pause recording' }))
      expect(await screen.findByLabelText(/^Paused at \d+:\d\d/)).toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: 'Stop' }))
      await waitFor(() => expect(db.recording).toBeNull())
    } finally {
      // The query library keeps this for the whole page.
      fireEvent(window, new Event('online'))
    }
  })

  it('brings the main window forward', async () => {
    const { user } = renderWidget('recording')
    await user.click(screen.getByRole('button', { name: 'Open AfterWords' }))
    expect(shell.open).toHaveBeenCalledOnce()
  })
})

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import type { Scenario } from '../mocks/data'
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

function renderApp(scenario: Scenario = 'recording', hash = '#/meetings/9') {
  const { server, db } = createMockServer(scenario)
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  window.location.hash = hash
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
  return { db, user: userEvent.setup() }
}

const scales = (meter: Element) =>
  Array.from(meter.children, (bar) => Number(/scaleY\(([\d.]+)\)/.exec((bar as HTMLElement).style.transform)?.[1]))
const REST = 0.15
const moving = (meter: Element) => scales(meter).some((s) => s > REST)

async function meters() {
  const recorder = await screen.findByRole('region', { name: /^Recorder/ })
  await within(recorder).findByRole('button', { name: 'Pause recording' })
  const mic = recorder.querySelector('[data-meter="mic"]')
  const system = recorder.querySelector('[data-meter="system"]')
  if (!mic || !system) throw new Error('meters not found')
  return { recorder, mic, system }
}

describe('level meters in the recording pill', () => {
  it('moves the bars of both sources from the level events', async () => {
    renderApp('recording')
    const { mic, system } = await meters()
    await waitFor(() => expect(moving(mic)).toBe(true))
    const before = scales(mic).join()
    await waitFor(() => expect(scales(mic).join()).not.toBe(before))
    await waitFor(() => expect(moving(system)).toBe(true))
    expect(mic).toHaveAttribute('title', 'Microphone level')
    expect(system).toHaveAttribute('title', 'PC sound level')
  })

  it('keeps the meters out of what a screen reader hears and never announces levels', async () => {
    renderApp('recording')
    const { recorder, mic } = await meters()
    await waitFor(() => expect(moving(mic)).toBe(true))
    expect(mic.closest('[aria-hidden="true"]')).not.toBeNull()
    const live = Array.from(recorder.querySelectorAll('[aria-live], [role="status"], [role="alert"]'))
    expect(live.map((el) => el.textContent).join('')).not.toMatch(/\d|level/i)
    expect(recorder).toHaveAccessibleName('Recorder: Microphone and computer audio')
  })

  it('says quietly when the microphone gives no sound, and stops saying it when paused', async () => {
    const { user } = renderApp('nosignal')
    const { recorder, mic } = await meters()
    const hint = await within(recorder).findByText('No sound from the microphone')
    expect(hint.closest('[aria-live="polite"]')).not.toBeNull()
    expect(hint).toHaveClass('hint')
    expect(scales(mic).every((s) => s === REST)).toBe(true)
    await user.click(within(recorder).getByRole('button', { name: 'Pause recording' }))
    await waitFor(() => expect(within(recorder).queryByText('No sound from the microphone')).toBeNull())
  })
})

describe('a recording that cannot be saved', () => {
  it('says so on the recording bar until it is saved again', async () => {
    const { db } = renderApp('recording')
    const recorder = await screen.findByRole('region', { name: 'Recorder: Microphone and computer audio' })
    if (!db.recording) throw new Error('not recording')
    db.recording.saveProblem = 'disk_full'
    expect(await within(recorder).findByRole('alert')).toHaveTextContent(/not being saved because the disk is full/)
    expect(recorder).toHaveAccessibleName('Recorder: The recording is not being saved')
    db.recording.saveProblem = undefined
    await waitFor(() => expect(within(recorder).queryByRole('alert')).toBeNull())
  })
})

describe('a recording stopped on a full disk', () => {
  // In the afternoon the recording is the latest meeting: the sample data also has one at 11:30 today.
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 5, 15, 15, 0) })
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('says so until there is space, and no longer that it records', async () => {
    const { db } = renderApp('recording')
    await screen.findByRole('region', { name: 'Recorder: Microphone and computer audio' })
    expect(await screen.findByText('Recording now')).toBeInTheDocument()
    if (!db.recording) throw new Error('not recording')
    db.recording.state = 'stopped'
    db.recording.saveProblem = 'disk_full'
    expect(await screen.findByRole('alert')).toHaveTextContent(/has stopped, but the disk is full\. Free up some space/)
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
    expect(screen.queryByText('Recording now')).toBeNull()
    expect(screen.getByText('Stopped')).toBeInTheDocument()
    window.location.hash = '#/'
    expect(await screen.findByRole('link', { name: /^Recording stopped/ })).toBeInTheDocument()
    db.recording = null
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })
})

describe('a recording on an almost full disk', () => {
  it('says how much fits, keeps recording, and can be dismissed', async () => {
    const { user } = renderApp('lowdisk')
    const recorder = await screen.findByRole('region', { name: 'Recorder: Microphone and computer audio' })
    const warning = await within(recorder).findByText(/almost full\. It had room for about 40 minutes/)
    expect(warning.closest('[aria-live="polite"]')).not.toBeNull()
    expect(warning).toHaveClass('hint')
    expect(within(recorder).getByRole('button', { name: 'Stop' })).toBeEnabled()
    await user.click(within(recorder).getByRole('button', { name: 'Dismiss the disk warning' }))
    expect(within(recorder).queryByText(/almost full/)).toBeNull()
  })

  it('makes way for the message that the audio is not being saved', async () => {
    const { db } = renderApp('lowdisk')
    const recorder = await screen.findByRole('region', { name: 'Recorder: Microphone and computer audio' })
    await within(recorder).findByText(/almost full/)
    if (!db.recording) throw new Error('not recording')
    db.recording.saveProblem = 'disk_full'
    expect(await within(recorder).findByRole('alert')).toHaveTextContent(/not being saved/)
    expect(within(recorder).queryByText(/almost full/)).toBeNull()
  })
})

describe('processing status', () => {
  it('shows the bar percent beside a measured step, and words only for a step without progress', async () => {
    const { db } = renderApp('default', '#/meetings/2')
    const list = await screen.findByRole('region', { name: 'All meetings' })
    const item = (await within(list).findByText('Transcribing')).closest('button')
    if (!item) throw new Error('item not found')
    const bar = within(item).getByRole('progressbar')
    await waitFor(() => expect(item).toHaveTextContent(`${bar.getAttribute('aria-valuenow') ?? ''}%`))
    expect(await screen.findByText(/^Transcribing, step 1 of 5, \d+% done$/)).toBeInTheDocument()

    const job = db.jobs.find((j) => j.meeting_id === 2 && j.state === 'running')
    if (!job) throw new Error('job not found')
    Object.assign(job, { kind: 'redo', step: 'summarize', step_index: 3, progress_known: false })
    await within(list).findByText('Redoing summary…')
    expect(await screen.findByText('Redoing the summary…')).toBeInTheDocument()
    const listed = within(list).getByText('Redoing summary…').closest('button')
    expect(listed).not.toHaveTextContent('%')
    expect(within(listed as HTMLElement).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '0')
  })

  it('stops a transcription, keeps the recording and starts it again', async () => {
    const user = userEvent.setup()
    renderApp('default', '#/meetings/2')
    await user.click(await screen.findByRole('button', { name: 'Stop transcribing' }))
    const status = await screen.findByRole('region', { name: 'Status' })
    expect(status).toHaveTextContent('Transcription stopped. The recording is kept')
    expect(await screen.findByText('This recording has not been transcribed.')).toBeInTheDocument()
    expect(within(await screen.findByRole('region', { name: 'All meetings' })).getByText('Transcription stopped')).toBeInTheDocument()
    await user.click(within(status).getByRole('button', { name: 'Transcribe now' }))
    expect(await screen.findByRole('button', { name: 'Stop transcribing' })).toBeInTheDocument()
    expect(screen.queryByText(/Transcription stopped/)).toBeNull()
  })
})

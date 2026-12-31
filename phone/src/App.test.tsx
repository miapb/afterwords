import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { App } from './App.tsx'
import type { Recording, Status } from './recorder.ts'
import type { Speech } from './speech.ts'

const IDLE: Status = {
  state: 'idle',
  id: null,
  duration_ms: 0,
  level: 0,
  lost_ms: 0,
  mic_silent: false,
  low_disk: false,
}
const DONE: Recording = {
  id: '1798655885000-00000001',
  started_at: 1_798_655_885_000,
  samples: 16_000 * 3753,
  lost_ms: 0,
  gaps: [],
  end: 'stopped',
}
const NO_MODEL: Speech = {
  modelHere: false,
  modelBytes: 574_041_195,
  doing: null,
  progress: 0,
  error: null,
  written: null,
}

let status: Status
let speech: Speech
let recordings: Recording[]
let microphone: boolean
let notifications: boolean
let calls: string[]
let fail: Record<string, string>
let args: unknown

beforeEach(() => {
  status = IDLE
  speech = NO_MODEL
  recordings = []
  microphone = true
  notifications = true
  calls = []
  fail = {}
  // jsdom has the element but not the method.
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
    this.open = true
  }
  mockIPC((command, payload) => {
    if (command === 'plugin:speech|state') return speech
    const name = command.replace(/^plugin:\w+\|/, '')
    if (name === 'status') return status
    if (name === 'player') return { id: null, positionMs: 0 }
    calls.push(name)
    args = payload
    // eslint-disable-next-line @typescript-eslint/only-throw-error -- the recorder answers with a word
    if (fail[name]) throw fail[name]
    if (name === 'prepare') return { microphone, notifications }
    if (name === 'list') return recordings
    if (name === 'start') status = { ...IDLE, state: 'recording', id: 'x' }
    if (name === 'stop') {
      status = IDLE
      recordings = [DONE]
    }
    if (name === 'remove') recordings = []
    return null
  })
})

afterEach(() => clearMocks())

const press = async (name: string) => userEvent.click(await screen.findByRole('button', { name }))

test('reminds to tell the others before each recording, then records, stops and lists', async () => {
  render(<App />)
  await press('Record')
  expect(await screen.findByRole('dialog', { name: 'Tell the others first' })).toBeVisible()
  expect(calls).not.toContain('start')
  await press('Start recording')

  expect(await screen.findByText('Recording')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Record' })).toBeNull()
  status = { ...status, duration_ms: 65_400 }
  expect(await screen.findByText('1:05')).toBeVisible()

  await press('Stop')
  const item = await screen.findByRole('article', { name: 'Wed 30 Dec 2026, 19:38' })
  expect(within(item).getByText('1:02:33')).toBeVisible()
  await press('Record')
  expect(await screen.findByRole('dialog')).toBeVisible()
})

test('says no to a recording without starting one', async () => {
  render(<App />)
  await press('Record')
  await press('Not now')
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(calls).not.toContain('start')
})

test('shows how to switch the microphone on', async () => {
  microphone = false
  render(<App />)
  await press('Record')
  expect(await screen.findByText(/may not use the microphone/)).toBeVisible()
  expect(screen.queryByRole('dialog')).toBeNull()
  await press('Open Settings')
  expect(calls).toContain('open_settings')
})

test('says what is missed without notifications', async () => {
  notifications = false
  render(<App />)
  await press('Record')
  expect(await screen.findByRole('dialog')).toHaveTextContent(/Notifications are off/)
  await press('Start recording')
  expect(calls).toContain('start')
})

test.each([
  ['disk-full', /The phone is full/],
  ['microphone-busy', /Something else uses the microphone/],
  ['something new', /That didn’t work/],
])('explains why it could not start: %s', async (word, text) => {
  fail.start = word
  render(<App />)
  await press('Record')
  await press('Start recording')
  expect(await screen.findByRole('alert')).toHaveTextContent(text)
})

test('a new page shows a recording that already runs, with its pause and warnings', async () => {
  status = { ...IDLE, state: 'paused', id: 'x', duration_ms: 5000, lost_ms: 1234, mic_silent: true, low_disk: true }
  render(<App />)
  expect(await screen.findByText('Paused')).toBeVisible()
  expect(screen.getByText(/microphone may be switched off/)).toBeVisible()
  expect(screen.getByText(/Little space is left/)).toBeVisible()
  expect(screen.getByText('Lost sound: 1.2 seconds.')).toBeVisible()
  await press('Go on recording')
  expect(calls).toEqual(['resume'])
})

test('a recording that ends by itself is in the list at once', async () => {
  status = { ...IDLE, state: 'recording', id: 'x' }
  render(<App />)
  await screen.findByText('Recording')
  recordings = [{ ...DONE, end: 'disk-full' }]
  act(() => {
    status = IDLE
  })
  expect(await screen.findByText('Stopped because the phone was full.')).toBeVisible()
})

test('tells what happened to a recording', async () => {
  recordings = [
    {
      ...DONE,
      end: 'closed',
      lost_ms: 400,
      gaps: [
        { at_ms: 1000, ms: 60_000, kind: 'paused' },
        { at_ms: 90_000, ms: 400, kind: 'lost' },
        { at_ms: 95_000, ms: 5_000, kind: 'paused' },
      ],
    },
  ]
  render(<App />)
  expect(await screen.findByText(/^Recovered\./)).toBeVisible()
  expect(screen.getByText('Paused 2 times because the microphone was in use or switched off, 1:05 in all.')).toBeVisible()
  expect(screen.getByText('Lost sound: 0.4 seconds.')).toBeVisible()
})

test('shares under a readable name and deletes only after a second press', async () => {
  recordings = [DONE]
  render(<App />)
  await press('Share')
  await waitFor(() => expect(calls).toContain('share'))
  expect(args).toEqual({ id: DONE.id, name: 'AfterWords Wed 30 Dec 2026, 19:38' })
  await press('Delete')
  expect(calls).not.toContain('remove')
  await press('Delete for good')
  expect(await screen.findByText(/Nothing recorded yet/)).toBeVisible()
  expect(calls).toContain('remove')
})

test('does not ask the recorder while the page is hidden', async () => {
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
  render(<App />)
  await new Promise((resolve) => setTimeout(resolve, 300))
  expect(screen.queryByRole('heading')).toBeNull()
  hidden.mockRestore()
  expect(await screen.findByRole('heading', { name: 'AfterWords' })).toBeVisible()
})

test('the speech model is fetched only when asked for', async () => {
  recordings = [DONE]
  render(<App />)
  await userEvent.click(await screen.findByRole('button', { name: 'Download it (574 MB)' }))
  expect(calls).toContain('download')
  expect(screen.queryByRole('button', { name: 'Write the transcript' })).not.toBeInTheDocument()
})

test('a transcript stands with its recording, and says what it took', async () => {
  recordings = [DONE, { ...DONE, id: '1798655885001-00000002' }]
  speech = {
    ...NO_MODEL,
    modelHere: true,
    written: {
      id: DONE.id,
      lines: [{ atS: 62, text: 'We move it to March.' }],
      recordingS: 3753,
      speechS: 3000,
      loadS: 2,
      tookS: 401,
      memoryMb: 900,
    },
  }
  render(<App />)
  expect(await screen.findByText(/We move it to March/)).toHaveTextContent('1:02 We move it to March.')
  expect(screen.getAllByText(/Written in/)).toHaveLength(1)
  expect(screen.getByText(/Written in/)).toHaveTextContent('Written in 6:41, for 1:02:33 of sound')
  await userEvent.click(screen.getByRole('button', { name: 'Write the transcript' }))
  expect(args).toEqual({ id: '1798655885001-00000002' })
})

import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { MOCK_CONNECTION } from '../api/connection'
import type { Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { openParticipants } from './openTab'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
  vi.unstubAllGlobals()
})

function renderApp(scenario: Scenario = 'default', hash = '#/') {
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
  return { db, server, user: userEvent.setup() }
}

describe('speaker labels', () => {
  it('turns labels on for a queued meeting from its header', async () => {
    const { user, db } = renderApp('default', '#/meetings/7')
    await openParticipants(user)
    await user.click(await screen.findByRole('checkbox', { name: 'Label speakers' }))
    await waitFor(() => expect(db.meetings.find((m) => m.id === 7)?.label_speakers).toBe(true))
  })

  it('adds labels to a processed meeting while its audio is kept, with a new summary', async () => {
    const { user, db } = renderApp('default', '#/meetings/5')
    const meeting = db.meetings.find((m) => m.id === 5)
    if (!meeting) throw new Error('no meeting')
    meeting.has_audio = true
    await openParticipants(user)
    await user.click(await screen.findByRole('button', { name: 'Add speaker labels' }))
    const dialog = screen.getByRole('dialog', { name: 'Add speaker labels?' })
    expect(within(dialog).getByRole('checkbox', { name: /Also write the summary again/ })).toBeChecked()
    const people = within(dialog).getByRole('spinbutton', { name: 'People in the call besides you' })
    await user.type(people, '0')
    expect(within(dialog).getByRole('button', { name: 'Add labels' })).toBeDisabled()
    await user.clear(people)
    await user.type(people, '3')
    await user.click(within(dialog).getByRole('button', { name: 'Add labels' }))
    await waitFor(() => expect(db.jobs.filter((j) => j.meeting_id === 5).at(-1)).toMatchObject({ kind: 'label', with_summary: true }))
    expect(meeting.status).toBe('queued')
    expect(meeting.other_voices).toBe(3)
  })

  it('asks how many are in the room before labelling', async () => {
    const { user, db } = renderApp('default', '#/meetings/7')
    await openParticipants(user)
    expect(await screen.findByRole('checkbox', { name: 'Label speakers' })).not.toBeChecked()
    expect(screen.queryByRole('spinbutton')).not.toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'Label speakers' }))
    const room = await screen.findByRole('spinbutton', { name: 'People in the room besides you' })
    await user.type(room, '1')
    await user.tab()
    const meeting = () => db.meetings.find((m) => m.id === 7)
    await waitFor(() => expect(meeting()?.room_voices).toBe(1))
    // The keyboard is on the page now, which the list would cover.
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Participants' })).not.toBeInTheDocument())
    await openParticipants(user)
    const again = await screen.findByRole('spinbutton', { name: 'People in the room besides you' })
    expect(again).toHaveValue(1)
    await user.clear(again)
    // Saved with the keyboard still in the list, so it stays.
    await user.tab({ shift: true })
    await waitFor(() => expect(meeting()?.room_voices).toBeNull())
    await waitFor(() => expect(again).not.toHaveAttribute('data-unsaved'))
    expect(screen.getByRole('dialog', { name: 'Participants' })).toBeInTheDocument()
  })

  it('keeps the list open after a click on an empty part of it', async () => {
    const { user, db } = renderApp('default', '#/meetings/7')
    await openParticipants(user)
    await user.click(await screen.findByRole('checkbox', { name: 'Label speakers' }))
    const room = await screen.findByRole('spinbutton', { name: 'People in the room besides you' })
    await user.type(room, '2')
    act(() => room.blur())
    expect(document.body).toHaveFocus()
    await waitFor(() => expect(db.meetings.find((m) => m.id === 7)?.room_voices).toBe(2))
    await waitFor(() => expect(room).not.toHaveAttribute('data-unsaved'))
    expect(screen.getByRole('dialog', { name: 'Participants' })).toBeInTheDocument()
  })

  it('says that the number of people was not saved, also when the keyboard went on', async () => {
    const { user, server } = renderApp('default', '#/meetings/7')
    await openParticipants(user)
    await user.click(await screen.findByRole('checkbox', { name: 'Label speakers' }))
    const room = await screen.findByRole('spinbutton', { name: 'People in the room besides you' })
    server.use(http.patch(`${MOCK_CONNECTION.baseUrl}/meetings/7`, () => HttpResponse.json({ detail: 'The disk is full.' }, { status: 507 })))
    await user.type(room, '2')
    await user.tab()
    expect(await screen.findByText(/^Not saved: /)).toBeInTheDocument()
  })

  it('keeps a number of people that cannot be used in sight when the keyboard goes on', async () => {
    const { user, db } = renderApp('default', '#/meetings/7')
    await openParticipants(user)
    await user.click(await screen.findByRole('checkbox', { name: 'Label speakers' }))
    const room = await screen.findByRole('spinbutton', { name: 'People in the room besides you' })
    await user.type(room, '99')
    await user.tab()
    expect(room).not.toHaveFocus()
    expect(room).toBeInTheDocument()
    expect(room).toBeInvalid()
    expect(db.meetings.find((m) => m.id === 7)?.room_voices ?? null).toBeNull()
  })

  it('takes nobody else in the room as an answer', async () => {
    const { user, db } = renderApp('default', '#/meetings/5')
    const meeting = db.meetings.find((m) => m.id === 5)
    if (!meeting) throw new Error('no meeting')
    meeting.has_audio = true
    await openParticipants(user)
    await user.click(await screen.findByRole('button', { name: 'Add speaker labels' }))
    await user.type(screen.getByRole('spinbutton', { name: 'People in the room besides you' }), '0')
    await user.click(screen.getByRole('button', { name: 'Add labels' }))
    await waitFor(() => expect(meeting.room_voices).toBe(0))
  })

  it('corrects which voice in the room is the user', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (!meeting) throw new Error('no meeting')
    const mic = meeting.segments.filter((s) => s.track === 'mic')
    mic.forEach((s) => (s.speaker = 'Speaker 8'))
    meeting.speakers.push({ label: 'Speaker 8', display_name: null, is_me: false, added: false, on_mic: true })
    await openParticipants(user)
    await user.click(await screen.findByRole('button', { name: 'Speaker 8 is me' }))
    await waitFor(() => expect(mic.every((s) => s.speaker === 'me')).toBe(true))
    // Voices of the call are never offered.
    expect(screen.queryByRole('button', { name: 'Speaker 1 is me' })).not.toBeInTheDocument()
  })

  it('adds a second voice of the user to theirs', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (!meeting) throw new Error('no meeting')
    const mic = meeting.segments.filter((s) => s.track === 'mic')
    const second = mic[0]
    if (!second) throw new Error('no line')
    second.speaker = 'Speaker 8'
    meeting.speakers.push({ label: 'Speaker 8', display_name: null, is_me: false, added: false, on_mic: true })
    const count = meeting.speakers.length
    await openParticipants(user)
    await user.click(await screen.findByRole('button', { name: 'Speaker 8 is me' }))
    await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Name of Speaker 8' })).not.toBeInTheDocument())
    expect(mic.every((s) => s.speaker === 'me')).toBe(true)
    expect(meeting.speakers).toHaveLength(count - 1)
    // With nobody else at the microphone there is nobody who could have been taken for the user.
    expect(screen.queryByRole('button', { name: 'Not me' })).not.toBeInTheDocument()
  })

  it('gives the lines of someone taken for the user to a new speaker', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (!meeting) throw new Error('no meeting')
    const [real, ...taken] = meeting.segments.filter((s) => s.track === 'mic')
    if (!real) throw new Error('no line')
    real.speaker = 'Speaker 8'
    meeting.speakers.push({ label: 'Speaker 8', display_name: null, is_me: false, added: false, on_mic: true })
    await openParticipants(user)
    await user.click(await screen.findByRole('button', { name: 'Not me' }))
    expect(await screen.findByRole('textbox', { name: 'Name of Speaker 3' })).toBeInTheDocument()
    // The user is still there, with nothing to play or to give away.
    expect(screen.getByRole('textbox', { name: 'Name of me' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Play a clip of me' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Not me' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Speaker 8 is me' }))
    await waitFor(() => expect(real.speaker).toBe('me'))
    expect(taken.every((s) => s.speaker === 'Speaker 3')).toBe(true)
  })

  it('plays a clip of a speaker while the audio is kept', async () => {
    const started: number[] = []
    class FakeAudioContext {
      destination = {}
      decodeAudioData = (data: ArrayBuffer) => Promise.resolve({ length: data.byteLength })
      createBufferSource = () => ({ buffer: null as unknown, onended: null, connect: () => undefined, stop: () => undefined, start: () => started.push(1) })
    }
    vi.stubGlobal('AudioContext', FakeAudioContext)
    const { user, db } = renderApp('default', '#/meetings/1')
    await openParticipants(user)
    await user.click(await screen.findByRole('button', { name: 'Play a clip of Speaker 1' }))
    await waitFor(() => expect(started).toHaveLength(1))
    expect(db.clipsPlayed).toEqual(['Speaker 1'])
    await user.click(screen.getByRole('button', { name: 'Stop the clip of Speaker 1' }))
    expect(await screen.findByRole('button', { name: 'Play a clip of Speaker 1' })).toBeInTheDocument()
  })

  it('says labels can no longer be added once the audio is deleted', async () => {
    const { user } = renderApp('default', '#/meetings/5')
    await openParticipants(user)
    expect(await screen.findByText('Labels can no longer be added: the audio was deleted.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add speaker labels' })).not.toBeInTheDocument()
  })

  it('removes labels only after confirmation', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    await openParticipants(user)
    expect(await screen.findByText('Speakers labelled')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Label speakers again' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Remove labels' }))
    const dialog = screen.getByRole('dialog', { name: 'Remove the speaker labels?' })
    expect(db.meetings.find((m) => m.id === 1)?.labels_state).toBe('done')
    await user.click(within(dialog).getByRole('button', { name: 'Remove labels' }))
    await waitFor(() => {
      const meeting = db.meetings.find((m) => m.id === 1)
      expect(meeting?.labels_state).toBeNull()
      expect(meeting?.segments.filter((s) => s.track === 'system').every((s) => s.speaker === 'others')).toBe(true)
    })
  })

  it('offers labelling beside the participants until it is done', async () => {
    const { user, db } = renderApp('default', '#/meetings/7')
    await user.click(await screen.findByRole('button', { name: 'Label speakers' }))
    const list = within(screen.getByRole('dialog', { name: 'Participants' }))
    await user.click(list.getByRole('checkbox', { name: 'Label speakers' }))
    await waitFor(() => expect(db.meetings.find((m) => m.id === 7)?.label_speakers).toBe(true))
    await user.keyboard('{Escape}')
    expect(await screen.findByRole('button', { name: 'Speaker labels on' })).toBeInTheDocument()

    window.location.hash = '#/meetings/1'
    expect(await screen.findByRole('button', { name: /^Participants: / })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^(Label speakers|Speaker labels on)$/ })).not.toBeInTheDocument()
  })

  it('says once that the built-in models are downloaded, and not after', async () => {
    const { user, db } = renderApp('default', '#/meetings/5')
    const meeting = db.meetings.find((m) => m.id === 5)
    if (!meeting) throw new Error('no meeting')
    meeting.has_audio = true
    await openParticipants(user)
    await user.click(await screen.findByRole('button', { name: 'Add speaker labels' }))
    const dialog = screen.getByRole('dialog', { name: 'Add speaker labels?' })
    expect(within(dialog).getByText(/a speaker model of about 120 MB is downloaded once from Hugging Face. The audio stays on this PC./)).toBeInTheDocument()
    stop?.()
    const next = renderApp('default', '#/meetings/5')
    next.db.speakerModelsPresent = true
    const again = next.db.meetings.find((m) => m.id === 5)
    if (again) again.has_audio = true
    await openParticipants(next.user)
    await next.user.click(await screen.findByRole('button', { name: 'Add speaker labels' }))
    const plain = screen.getByRole('dialog', { name: 'Add speaker labels?' })
    expect(within(plain).queryByText(/downloaded once/)).not.toBeInTheDocument()
  })

  it('shows the built-in model and asks for no token', async () => {
    renderApp('default', '#/settings/speakers')
    const section = await screen.findByRole('region', { name: 'Speaker labels' })
    expect(await within(section).findByText(/about 120 MB, from Hugging Face/)).toBeInTheDocument()
    expect(within(section).queryByRole('radio')).not.toBeInTheDocument()
    expect(within(section).queryByLabelText(/token/i)).not.toBeInTheDocument()
  })

  it('saves the default for new meetings', async () => {
    const { user, db } = renderApp('default', '#/settings/speakers')
    const section = await screen.findByRole('region', { name: 'Speaker labels' })
    await user.click(within(section).getByRole('checkbox', { name: 'Label speakers in new meetings' }))
    await within(section).findByText('Saved')
    expect(db.settings.label_speakers_default).toBe(false)
  })
})

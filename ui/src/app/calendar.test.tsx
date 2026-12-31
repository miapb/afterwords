import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { delay, http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { CallQuestion } from '../features/recording/CallQuestion'
import { canBeRecorded, whenText } from '../lib/nextMeetings'
import { mockCalendar, type Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

const KICK_OFF = 'Project kick-off with the harbour team'
const LINK = 'https://calendar.example.com/private-0a1b2c/basic.ics'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

function renderApp(hash = '', scenario: Scenario = 'calendar', what = <App />) {
  const { server, db } = createMockServer(scenario)
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  window.location.hash = hash
  const client = createQueryClient()
  const view = render(<Providers client={client}>{what}</Providers>)
  stop = () => {
    view.unmount()
    client.clear()
    server.close()
  }
  return { client, db, server, user: userEvent.setup() }
}

describe('the next meetings on the front page', () => {
  it('show what is on now and what comes, and only the first can be recorded', async () => {
    const { db, user } = renderApp()
    const next = await screen.findByRole('region', { name: 'Next meetings' })
    const rows = within(next).getAllByRole('listitem')
    expect(rows).toHaveLength(4)
    expect(rows[0]).toHaveTextContent(KICK_OFF)
    expect(rows[0]).toHaveTextContent('Now')
    expect(rows[1]).toHaveTextContent('Tomorrow')
    expect(within(next).getAllByRole('button')).toHaveLength(1)
    await user.click(within(next).getByRole('button', { name: `Record ${KICK_OFF}` }))
    await waitFor(() => expect(db.recording).not.toBeNull())
    expect(db.meetings.at(-1)?.title).toBe(KICK_OFF)
    expect(await screen.findByRole('heading', { level: 1, name: KICK_OFF })).toBeInTheDocument()
  })

  it('are not there without a calendar', async () => {
    renderApp('', 'default')
    await screen.findByText('Latest meeting')
    expect(screen.queryByText('Next meetings')).toBeNull()
  })

  it('say so when the week is empty or the calendar could not be read', async () => {
    const { client, db } = renderApp()
    await screen.findByText(KICK_OFF)
    db.calendar = { ...mockCalendar(new Date()), meetings: [] }
    await client.invalidateQueries({ queryKey: ['calendar'] })
    await screen.findByText('Nothing in the next seven days.')
    db.calendar = { ...mockCalendar(new Date()), problem: 'The calendar did not answer.' }
    await client.invalidateQueries({ queryKey: ['calendar'] })
    // What was read before still helps.
    await screen.findByText(KICK_OFF)
    expect(screen.getByRole('link', { name: 'See why' })).toHaveAttribute('href', '#/settings/calendar')
  })
})

describe('when a meeting is', () => {
  const meeting = (start: string, end: string) => ({ id: 'a', title: 'A', start, end })
  const now = new Date(2027, 2, 27, 23, 57)
  const at = (day: number, hour: number) => new Date(2027, 2, day, hour).toISOString()

  it.each([
    [meeting(at(27, 23), at(28, 1)), 'Now', true],
    [meeting(new Date(2027, 2, 27, 23, 59).toISOString(), at(28, 1)), 'Today', true],
    [meeting(at(28, 0), at(28, 1)), 'Tomorrow', true],
    // Summer time starts on the 28th in much of Europe: that day has 23 hours.
    [meeting(at(28, 23), at(29, 0)), 'Tomorrow', false],
    [meeting(at(29, 0), at(29, 1)), 'Monday 29 March', false],
  ])('%j is %s', (m, text, recorded) => {
    expect(whenText(m, now, 'en-GB')).toBe(text)
    expect(canBeRecorded(m, now)).toBe(recorded)
  })
})

describe('the question about a call', () => {
  it('has the title of the meeting that is on, and the recording gets it', async () => {
    const { db, user } = renderApp('', 'call-calendar', <CallQuestion />)
    const question = await screen.findByRole('alertdialog')
    expect(question).toHaveAccessibleDescription(`${KICK_OFF}. Microsoft Teams is using the microphone.`)
    expect(within(question).getByText(KICK_OFF)).toHaveAttribute('title', KICK_OFF)
    expect(within(question).queryByText('AfterWords')).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await waitFor(() => expect(db.recording).not.toBeNull())
    expect(db.meetings.at(-1)?.title).toBe(KICK_OFF)
  })
})

describe('the question about a meeting without a call', () => {
  it('starts a recording with the title of the meeting', async () => {
    const { db, user } = renderApp('', 'room-meeting', <CallQuestion />)
    const question = await screen.findByRole('alertdialog', { name: 'Start recording with AfterWords?' })
    expect(question).toHaveAccessibleDescription(`${KICK_OFF} has started.`)
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await waitFor(() => expect(db.recording).not.toBeNull())
    expect(db.meetings.at(-1)?.title).toBe(KICK_OFF)
  })

  it('goes away with Not now', async () => {
    const { db, user } = renderApp('', 'room-meeting', <CallQuestion />)
    await user.click(await screen.findByRole('button', { name: 'Not now' }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(db.recording).toBeNull()
  })
})

describe('Calendar in Settings', () => {
  it('asks at meetings only when that is turned on, and not without a calendar', async () => {
    const { db, user } = renderApp('#/settings/calendar')
    const choice = await screen.findByRole('checkbox', { name: 'Ask to record when a meeting starts' })
    expect(choice).not.toBeChecked()
    await user.click(choice)
    await waitFor(() => expect(db.settings.ask_at_meetings).toBe(true))
    expect(choice).toBeChecked()
    await user.click(screen.getByRole('button', { name: 'Disconnect' }))
    await waitFor(() => expect(screen.queryByRole('checkbox', { name: 'Ask to record when a meeting starts' })).toBeNull())
  })

  it('connects and disconnects, and does not keep the link', async () => {
    const { client, db, user } = renderApp('#/settings/calendar', 'default')
    const field = await screen.findByLabelText('Private calendar link')
    expect(field).toHaveAttribute('type', 'password')
    const connect = screen.getByRole('button', { name: 'Connect' })
    expect(connect).toBeDisabled()
    await user.type(field, 'calendar')
    await user.click(connect)
    expect(await screen.findByRole('alert')).toHaveTextContent('That is not a calendar link.')
    await user.clear(field)
    await user.type(field, LINK)
    await user.click(connect)
    await screen.findByText('Connected to calendar.google.com')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByRole('heading', { name: 'Calendar' })).toHaveFocus()
    expect(JSON.stringify(client.getMutationCache().getAll().map((m) => m.state.variables))).not.toContain('private')

    await user.click(screen.getByRole('button', { name: 'Disconnect' }))
    expect(await screen.findByLabelText('Private calendar link')).toHaveValue('')
    expect(db.calendar).toBeNull()
  })

  it('says why the calendar could not be read, until it can', async () => {
    const { client, db, user } = renderApp('#/settings/calendar')
    await screen.findByText('Connected to calendar.google.com')
    db.calendar = { ...mockCalendar(new Date()), problem: 'The calendar did not answer.' }
    await client.invalidateQueries({ queryKey: ['calendar'] })
    expect(await screen.findByRole('alert')).toHaveTextContent('The calendar did not answer.')
    await user.click(screen.getByRole('button', { name: 'Read now' }))
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })

  it('shows that the link stays behind when only that failed', async () => {
    const { db, server, user } = renderApp('#/settings/calendar')
    const url = '*/calendar/link'
    server.use(
      http.delete(url, () => {
        db.calendar = null
        return HttpResponse.json({ detail: 'The calendar is disconnected, but its link could not be removed.' }, { status: 503 })
      }),
    )
    await user.click(await screen.findByRole('button', { name: 'Disconnect' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The calendar is disconnected, but')
    await screen.findByLabelText('Private calendar link')
  })

  it('has the steps for each calendar, and warns that the one of iCloud is public', async () => {
    const { user } = renderApp('#/settings/calendar', 'default')
    await user.click(await screen.findByText('Where do I find the link?'))
    for (const name of ['Google Calendar', 'Outlook', 'iCloud', 'Nextcloud']) expect(screen.getByRole('heading', { name })).toBeVisible()
    expect(screen.getByText(/^This makes the calendar public/)).toBeVisible()
  })
})

describe('the invited people under Participants', () => {
  const openPeople = async () => {
    const view = renderApp('#/meetings/1')
    await view.user.click(await screen.findByRole('button', { name: /^Participants:/ }))
    return view
  }
  const names = () => within(screen.getByRole('list', { name: 'Invited' })).getAllByRole('button').map((b) => b.textContent)
  const nameOf = (label: string) => screen.getByRole('textbox', { name: `Name of ${label}` })

  it('gives a pressed name to the first speaker without one, and goes away with the last', async () => {
    const { user } = await openPeople()
    expect(names()).toEqual(['Freja Lind', 'Ines Duarte', 'Tomasz Zieliński'])
    expect(screen.getByText(/Press a name to use it for Speaker 1\./)).toBeVisible()
    expect(nameOf('Speaker 1')).toHaveValue('Speaker 1')

    await user.click(screen.getByRole('button', { name: 'Ines Duarte' }))
    await waitFor(() => expect(nameOf('Speaker 1')).toHaveValue('Ines Duarte'))
    await screen.findByText(/use it for Speaker 2\./)
    expect(names()).toEqual(['Freja Lind', 'Tomasz Zieliński'])
    // The keyboard goes on to the next name.
    await waitFor(() => expect(screen.getByRole('button', { name: 'Tomasz Zieliński' })).toHaveFocus())

    await user.keyboard('{Enter}')
    await waitFor(() => expect(nameOf('Speaker 2')).toHaveValue('Tomasz Zieliński'))
    await waitFor(() => expect(screen.queryByRole('list', { name: 'Invited' })).toBeNull())
  })

  it('gives it to the speaker that was just listened to', async () => {
    const { user } = await openPeople()
    await user.click(screen.getByRole('button', { name: 'Play a clip of Speaker 2' }))
    await screen.findByText(/use it for Speaker 2\./)
    await user.click(screen.getByRole('button', { name: 'Freja Lind' }))
    await waitFor(() => expect(nameOf('Speaker 2')).toHaveValue('Freja Lind'))
    expect(nameOf('Speaker 1')).toHaveValue('Speaker 1')
  })

  it('adds the person when the voices are not told apart', async () => {
    const { client, db, user } = await openPeople()
    const meeting = db.meetings.find((m) => m.id === 1)
    if (!meeting) throw new Error('no meeting')
    meeting.speakers = meeting.speakers.filter((s) => s.is_me)
    await client.invalidateQueries()
    await screen.findByText(/Press a name to add it\./)
    await user.click(screen.getByRole('button', { name: 'Freja Lind' }))
    await waitFor(() => expect(meeting.speakers.some((s) => s.added && s.display_name === 'Freja Lind')).toBe(true))
    await waitFor(() => expect(names()).toEqual(['Ines Duarte', 'Tomasz Zieliński']))
  })

  it('never takes away a name that was just typed', async () => {
    const { db, user } = await openPeople()
    await user.clear(nameOf('Speaker 1'))
    await user.type(nameOf('Speaker 1'), 'Kim')
    // Pressed while the name is on its way, and the text still says Speaker 1.
    await user.click(screen.getByRole('button', { name: 'Freja Lind' }))
    await screen.findByText(/use it for Speaker 2\./)
    const speakers = () => db.meetings.find((m) => m.id === 1)?.speakers.map((s) => s.display_name)
    expect(speakers()).toEqual([null, 'Kim', null])
    await waitFor(() => expect(screen.getByRole('button', { name: 'Freja Lind' })).not.toHaveAttribute('aria-disabled'))
    await user.click(screen.getByRole('button', { name: 'Freja Lind' }))
    await waitFor(() => expect(speakers()).toEqual([null, 'Kim', 'Freja Lind']))
  })

  it('takes one name at a time, until the page has the new list', async () => {
    const { db, server, user } = await openPeople()
    let answers = 0
    server.use(
      http.get('*/meetings/1', async () => {
        answers += 1
        // The look before the name is given is quick, the new list after it is slow.
        if (answers > 1) await delay(300)
        return undefined
      }),
    )
    await user.click(screen.getByRole('button', { name: 'Freja Lind' }))
    await waitFor(() => expect(db.meetings.find((m) => m.id === 1)?.speakers[1]?.display_name).toBe('Freja Lind'))
    await user.click(screen.getByRole('button', { name: 'Ines Duarte' }))
    await screen.findByText(/use it for Speaker 2\./)
    expect(nameOf('Speaker 1')).toHaveValue('Freja Lind')
    expect(nameOf('Speaker 2')).toHaveValue('Speaker 2')
  })

  it('takes a double click for one', async () => {
    const { user } = await openPeople()
    await user.dblClick(screen.getByRole('button', { name: 'Ines Duarte' }))
    await waitFor(() => expect(nameOf('Speaker 1')).toHaveValue('Ines Duarte'))
    expect(nameOf('Speaker 2')).toHaveValue('Speaker 2')
  })

  it('shows a long list in part', async () => {
    const { client, db, user } = await openPeople()
    const meeting = db.meetings.find((m) => m.id === 1)
    if (!meeting) throw new Error('no meeting')
    meeting.invited = Array.from({ length: 30 }, (_, i) => `Person ${String(i + 10)}`)
    await client.invalidateQueries()
    await user.click(await screen.findByRole('button', { name: 'Show all 30' }))
    expect(names()).toHaveLength(30)
    expect(screen.getByRole('button', { name: 'Person 22' })).toHaveFocus()
  })

  it('is not there for a meeting without an invitation', async () => {
    const { user } = renderApp('#/meetings/1', 'default')
    await user.click(await screen.findByRole('button', { name: /^Participants:/ }))
    expect(screen.queryByRole('list', { name: 'Invited' })).toBeNull()
  })
})

describe('classic Outlook on this PC', () => {
  const calendarPage = () => screen.findByRole('region', { name: 'Calendar' })

  it('is connected without a link, and disconnected again', async () => {
    const { user } = renderApp('#/settings/calendar', 'outlook')
    const page = await calendarPage()
    await user.click(await within(page).findByRole('button', { name: 'Connect Outlook' }))
    await within(page).findByText('Connected to Outlook on this PC')
    expect(page).toHaveTextContent('every 15 minutes, while Outlook is open.')
    await user.click(within(page).getByRole('button', { name: 'Disconnect' }))
    await within(page).findByRole('button', { name: 'Connect Outlook' })
  })

  it('says why when Outlook is closed, and that names are left out', async () => {
    const { client, db, server, user } = renderApp('#/settings/calendar', 'outlook')
    server.use(http.put('*/calendar/outlook', () => HttpResponse.json({ detail: 'Outlook is not open.' }, { status: 409 })))
    const page = await calendarPage()
    await user.click(await within(page).findByRole('button', { name: 'Connect Outlook' }))
    expect(await within(page).findByRole('alert')).toHaveTextContent('Outlook is not open.')
    db.calendar = { ...mockCalendar(new Date()), host: null, outlook: true, outlook_here: true, names_left_out: true }
    await client.invalidateQueries({ queryKey: ['calendar'] })
    await within(page).findByText(/The names of who is invited are left out/)
  })

  it('is not offered on other PCs', async () => {
    renderApp('#/settings/calendar', 'default')
    const page = await calendarPage()
    await within(page).findByLabelText('Private calendar link')
    expect(within(page).queryByRole('button', { name: 'Connect Outlook' })).toBeNull()
  })
})

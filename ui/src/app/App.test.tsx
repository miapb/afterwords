import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { MOCK_CONNECTION } from '../api/connection'
import type { MockDb, Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'
import { openNotes, openParticipants } from './openTab'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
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

/** Media queries as a window of this width would answer them; jsdom answers none. */
function mockWidth(width: number) {
  return vi.spyOn(window, 'matchMedia').mockImplementation((query: string) => {
    const max = /max-width: (\d+)px/.exec(query)
    return {
      matches: max ? width <= Number(max[1]) : false,
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    } as unknown as MediaQueryList
  })
}

const OTHER_WAYS = ['Notes without a recording', 'From an audio file', 'Compare notes']

/** A recording started from the tray or the small window. */
function startElsewhere(db: MockDb) {
  db.recording = { meetingId: 1, state: 'recording', startedAt: Date.now(), pausedMs: 0, pausedAt: null }
}

/** A button in the side menu; the first home page has a New recording of its own. */
const sideButton = async (name: string) =>
  within(await screen.findByRole('navigation', { name: 'Meetings and settings' })).findByRole('button', { name })

describe('the app against the mock service', () => {
  it('lists meetings by day with their status', async () => {
    renderApp()
    const list = await screen.findByRole('region', { name: 'All meetings' })
    await within(list).findByText('Weekly sync: release planning')
    expect(within(list).getByRole('heading', { name: 'Today' })).toBeInTheDocument()
    expect(within(list).getByRole('heading', { name: 'Yesterday' })).toBeInTheDocument()
    expect(within(list).getAllByText('Summary failed, retry').length).toBeGreaterThan(0)
    expect(within(list).getByText('Queued')).toBeInTheDocument()
    expect(await sideButton('New recording')).toBeInTheDocument()
  })

  it('opens a meeting with its summary and says what the cloud engine is sent', async () => {
    const { user } = renderApp()
    const list = await screen.findByRole('region', { name: 'All meetings' })
    const row = await within(list).findByRole('button', { name: /Weekly sync: release planning/ })
    await user.click(row)
    expect(await screen.findByRole('heading', { name: 'Decisions' })).toBeInTheDocument()
    expect(await screen.findByText('Sent to api.anthropic.com')).toBeInTheDocument()
    expect(row).toHaveAttribute('aria-current', 'true')
    expect(window.location.hash).toBe('#/meetings/1')
  })

  it('shows the language of a meeting by its name, also one the app is not made for', async () => {
    const { db } = renderApp('default', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (!meeting) throw new Error('no meeting')
    meeting.language = 'is'
    expect(await screen.findByText('Icelandic')).toBeInTheDocument()
    expect(screen.queryByText('is')).toBeNull()
  })

  it('opens on the summary and shows one part at a time, switched with the tabs or the arrow keys', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const summary = await screen.findByRole('tab', { name: 'Summary' })
    expect(summary).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tabpanel', { name: 'Summary' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Summary' })).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Your notes' })).not.toBeInTheDocument()

    summary.focus()
    await user.keyboard('{ArrowRight}')
    const items = screen.getByRole('tab', { name: /^Action items/ })
    expect(items).toHaveAttribute('aria-selected', 'true')
    expect(items).toHaveFocus()
    expect(screen.getByRole('region', { name: 'Action items' })).toBeInTheDocument()
  })

  it('opens a meeting without a summary with your notes beside', async () => {
    renderApp('default', '#/meetings/12')
    expect(await screen.findByRole('button', { name: 'Notes' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('textbox', { name: 'Your notes' })).toBeVisible()
    expect(screen.queryByRole('tab', { name: 'Summary' })).not.toBeInTheDocument()
  })

  it('shows a failed meeting with its error and retries it', async () => {
    const { user, db } = renderApp('default', '#/meetings/3')
    const status = await screen.findByRole('region', { name: 'Status' })
    expect(
      within(status).getByText('The summary could not be written: Ollama is not running at http://127.0.0.1:11434.'),
    ).toBeInTheDocument()
    expect(status).toHaveClass('failed')
    await user.click(within(status).getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(db.jobs.filter((j) => j.meeting_id === 3).at(-1)?.state).toBe('running'))
  })

  it('folds the side menu away and brings it back, and remembers the choice', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    await screen.findByRole('heading', { name: 'Weekly sync: release planning', level: 1 })
    expect(screen.queryByRole('button', { name: 'Show meetings' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Hide the side menu' }))
    // It slides out first.
    await waitFor(() => expect(screen.queryByRole('navigation', { name: 'Meetings and settings' })).not.toBeInTheDocument())
    expect(localStorage.getItem('meetingnotes.sidebarFolded')).toBe('true')
    const show = screen.getByRole('button', { name: 'Show meetings' })
    // Focus moves just after the button is drawn.
    await waitFor(() => expect(show).toHaveFocus())

    await user.click(show)
    expect(screen.getByRole('navigation', { name: 'Meetings and settings' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Hide the side menu' })).toHaveFocus()
  })

  it('brings the folded side menu back for search results', async () => {
    localStorage.setItem('meetingnotes.sidebarFolded', 'true')
    const { user } = renderApp('default', '#/meetings/1')
    await screen.findByRole('heading', { name: 'Weekly sync: release planning', level: 1 })
    const field = screen.getByRole('searchbox', { name: 'Search meetings' })
    await user.type(field, 'plan{Enter}')
    expect(await screen.findByRole('navigation', { name: 'Meetings and settings' })).toBeInTheDocument()
    expect(field).toHaveFocus()
  })

  it('has one button in the side menu that records at once, and the other ways behind its arrow', async () => {
    const { user, db } = renderApp('standup', '#/meetings/1')
    await user.click(await sideButton('More ways to start'))
    const menu = screen.getByRole('menu', { name: 'Ways to start a meeting' })
    expect(within(menu).getAllByRole('group').map((g) => g.getAttribute('aria-label'))).toEqual(['Record the next meeting in', 'Record as', 'Other ways'])
    expect(within(within(menu).getByRole('group', { name: 'Other ways' })).getAllByRole('menuitem').map((m) => m.textContent)).toEqual(OTHER_WAYS)
    await user.keyboard('{Escape}')
    expect(await sideButton('More ways to start')).toHaveFocus()
    expect(screen.queryByRole('button', { name: 'New meeting' })).not.toBeInTheDocument()

    await user.click(await sideButton('New recording'))
    await waitFor(() => expect(db.recording).not.toBeNull())
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('keeps the ways without a recording while one runs', async () => {
    const { user, db } = renderApp('recording', '#/')
    const count = db.meetings.length
    await user.click(await sideButton('Add notes or a file'))
    expect(screen.getAllByRole('menuitem').map((m) => m.textContent)).toEqual(OTHER_WAYS)
    await user.click(screen.getByRole('menuitem', { name: 'Notes without a recording' }))
    await user.type(screen.getByRole('textbox', { name: 'Title' }), 'Notes on the side{Enter}')
    expect(await screen.findByRole('heading', { name: 'Notes on the side', level: 1 })).toBeInTheDocument()
    expect(db.meetings).toHaveLength(count + 1)
    expect(db.recording).not.toBeNull()
  })

  it('closes the notes form when a recording starts, and keeps it closed after', async () => {
    const { user, db } = renderApp('default', '#/action-items')
    await user.click(await screen.findByRole('button', { name: 'Hide the side menu' }))
    await waitFor(() => expect(screen.queryByRole('navigation', { name: 'Meetings and settings' })).not.toBeInTheDocument())
    await user.click(await screen.findByRole('button', { name: 'More ways to start' }))
    await user.click(screen.getByRole('menuitem', { name: 'Notes without a recording' }))
    expect(screen.getByRole('textbox', { name: 'Title' })).toHaveFocus()
    await user.click(screen.getByRole('button', { name: 'New recording' }))
    const recorder = await screen.findByRole('region', { name: /^Recorder/ })
    expect(screen.queryByRole('textbox', { name: 'Title' })).not.toBeInTheDocument()
    await user.click(within(recorder).getByRole('button', { name: 'Stop' }))
    expect(await screen.findByRole('button', { name: 'New recording' })).toBeInTheDocument()
    expect(db.recording).toBeNull()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('does not say why an earlier start failed while a recording runs', async () => {
    const { user, db, server } = renderApp('default', '#/action-items')
    server.use(http.post(`${MOCK_CONNECTION.baseUrl}/recording/start`, () => HttpResponse.json({ detail: 'No microphone was found.' }, { status: 409 })))
    await user.click(await sideButton('New recording'))
    expect(await screen.findByText('No microphone was found.')).toBeInTheDocument()
    startElsewhere(db)
    expect(await sideButton('Add notes or a file')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText('No microphone was found.')).not.toBeInTheDocument())
  })

  it('says why a start failed after a recording that could not be saved', async () => {
    const { user, db, server } = renderApp('recording', '#/action-items')
    if (!db.recording) throw new Error('not recording')
    db.recording.state = 'stopped'
    db.recording.saveProblem = 'disk_full'
    server.use(http.post(`${MOCK_CONNECTION.baseUrl}/recording/start`, () => HttpResponse.json({ detail: 'The last recording could not be saved yet.' }, { status: 409 })))
    await user.click(await sideButton('New recording'))
    expect(await screen.findByText('The last recording could not be saved yet.')).toBeInTheDocument()
    // Still there once the state of the recorder has been read again.
    await act(() => new Promise((done) => setTimeout(done, 1500)))
    expect(screen.getByText('The last recording could not be saved yet.')).toBeInTheDocument()
  })

  it('says that a start failed, also when another way was chosen meanwhile', async () => {
    const { user, server } = renderApp('default', '#/action-items')
    let answer: () => void = () => undefined
    const waiting = new Promise<void>((done) => (answer = done))
    server.use(
      http.post(`${MOCK_CONNECTION.baseUrl}/recording/start`, async () => {
        await waiting
        return HttpResponse.json({ detail: 'No microphone was found.' }, { status: 409 })
      }),
    )
    await user.click(await sideButton('New recording'))
    await user.click(await sideButton('More ways to start'))
    await user.click(screen.getByRole('menuitem', { name: 'Notes without a recording' }))
    expect(await sideButton('Starting…')).toBeDisabled()
    answer()
    expect(await screen.findByText('No microphone was found.')).toBeInTheDocument()
  })

  it('keeps the open menu in reach of the keyboard when a recording starts from elsewhere', async () => {
    const { user, db } = renderApp('default', '#/action-items')
    await user.click(await sideButton('More ways to start'))
    expect(screen.getByRole('menuitem', { name: 'General' })).toHaveFocus()
    startElsewhere(db)
    await sideButton('Add notes or a file')
    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'Notes without a recording' })).toHaveFocus())
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    expect(await sideButton('Add notes or a file')).toHaveFocus()
  })

  it('has the same ways in the top bar while the side menu is hidden', async () => {
    const { user } = renderApp('default', '#/action-items')
    await user.click(await screen.findByRole('button', { name: 'Hide the side menu' }))
    await waitFor(() => expect(screen.queryByRole('navigation', { name: 'Meetings and settings' })).not.toBeInTheDocument())
    await user.click(await screen.findByRole('button', { name: 'More ways to start' }))
    expect(screen.getAllByRole('menuitem').map((m) => m.textContent)).toEqual(expect.arrayContaining(['Retro', ...OTHER_WAYS]))
    await user.click(screen.getByRole('menuitem', { name: 'Compare notes' }))
    expect(await screen.findByRole('heading', { name: 'Notes comparison', level: 1 })).toBeInTheDocument()
  })

  it('shows one settings section at a time, picked in the settings menu', async () => {
    const { user } = renderApp('default', '#/settings')
    const menu = await screen.findByRole('navigation', { name: 'Settings sections' })
    expect(within(menu).getByRole('button', { name: 'Engines' })).toHaveAttribute('aria-current', 'page')
    await screen.findByRole('heading', { name: 'Engines', level: 2 })
    const backup = within(menu).getByRole('button', { name: 'Backup' })
    await user.click(backup)
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Backup', level: 2 })).toHaveFocus())
    expect(backup).toHaveAttribute('aria-current', 'page')
    expect(window.location.hash).toBe('#/settings/backup')
    expect(screen.getAllByRole('heading', { level: 2 })).toHaveLength(1)
    // Every entry leads to a section.
    for (const entry of within(menu).getAllByRole('button')) {
      await user.click(entry)
      expect(await screen.findByRole('heading', { level: 2 })).toHaveFocus()
    }
  })

  it('gives Settings the whole side menu, with a way back to the meeting that was open', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const side = await screen.findByRole('navigation', { name: 'Meetings and settings' })
    await user.click(within(side).getByRole('button', { name: 'Settings' }))
    await within(side).findByRole('navigation', { name: 'Settings sections' })
    expect(within(side).queryByRole('region', { name: 'All meetings' })).not.toBeInTheDocument()
    expect(within(side).queryByRole('button', { name: 'More ways to start' })).not.toBeInTheDocument()
    await user.click(within(side).getByRole('button', { name: 'Tags' }))

    await user.click(within(side).getByRole('button', { name: 'Back to meetings' }))
    expect(await within(side).findByRole('region', { name: 'All meetings' })).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Settings sections' })).not.toBeInTheDocument()
    expect(window.location.hash).toBe('#/')
  })

  it('shows the side menu in Settings even when it was folded away', async () => {
    localStorage.setItem('meetingnotes.sidebarFolded', 'true')
    renderApp('default', '#/settings')
    const side = await screen.findByRole('navigation', { name: 'Meetings and settings' })
    expect(within(side).getByRole('button', { name: 'Back to meetings' })).toBeInTheDocument()
    expect(within(side).queryByRole('button', { name: 'Hide the side menu' })).not.toBeInTheDocument()
  })

  it('closes the narrow side menu on a settings section and moves focus to it', async () => {
    const media = mockWidth(600)
    try {
      const { user } = renderApp('default', '#/settings')
      await screen.findByRole('heading', { name: 'Engines', level: 2 })
      await user.click(screen.getByRole('button', { name: 'Show meetings' }))
      const menu = screen.getByRole('navigation', { name: 'Settings sections' })
      await user.click(within(menu).getByRole('button', { name: 'Backup' }))
      await waitFor(() => expect(screen.getByRole('heading', { name: 'Backup', level: 2 })).toHaveFocus())
      expect(screen.getByRole('main')).not.toHaveAttribute('inert')
    } finally {
      media.mockRestore()
    }
  })

  it('folds a day in the meeting list away and brings it back', async () => {
    const { user } = renderApp()
    const [title] = await screen.findAllByText('Weekly sync: release planning')
    const day = title?.closest('section')
    if (!day) throw new Error('no day')
    const heading = within(day).getByRole('button', { expanded: true })
    await user.click(heading)
    expect(heading).toHaveAttribute('aria-expanded', 'false')
    expect(title).not.toBeVisible()
    // The arrow keys step over what is folded away.
    await user.keyboard('{ArrowDown}')
    expect(document.activeElement).not.toBe(heading)
    expect(day).not.toContainElement(document.activeElement as HTMLElement)
    await user.click(heading)
    expect(title).toBeVisible()
  })

  it('shows the empty state on a new install', async () => {
    renderApp('empty')
    expect(await screen.findByRole('heading', { name: 'Record your first meeting' })).toBeInTheDocument()
  })

  it('starts the first recording from the first home page', async () => {
    const { user, db } = renderApp('empty')
    const hero = (await screen.findByRole('heading', { name: 'Record your first meeting' })).parentElement
    if (!hero) throw new Error('no hero')
    const record = within(hero).getByRole('button', { name: 'New recording' })
    await waitFor(() => expect(record).toBeEnabled())
    await user.click(record)
    await waitFor(() => expect(db.recording).not.toBeNull())
  })

  it('makes a running recording unmistakable, pauses it and says so', async () => {
    const { user, db } = renderApp('recording', '#/meetings/9')
    const meeting = db.meetings.find((m) => m.id === 9)
    if (!meeting) throw new Error('no meeting')
    meeting.engine = 'claude_api'
    expect(await screen.findByText('After Stop, the text goes to api.anthropic.com')).toBeInTheDocument()
    expect(screen.getByTitle(/^No sound is sent\. After Stop, the transcript and your notes are sent to Anthropic/)).toBeInTheDocument()
    const recorder = await screen.findByRole('region', { name: /^Recorder/ })
    const pause = await within(recorder).findByRole('button', { name: 'Pause recording' })
    expect(within(recorder).getByRole('button', { name: 'Stop' })).toBeInTheDocument()
    expect(document.title).toContain('Recording')
    expect(recorder).toHaveAccessibleName('Recorder: Microphone and computer audio')
    expect(await screen.findByText('Microphone and computer audio')).toBeInTheDocument()
    await user.click(pause)
    await within(recorder).findByRole('button', { name: 'Resume recording' })
    expect(within(recorder).getByRole('status')).toHaveTextContent('Recording paused')
    expect(db.recording?.state).toBe('paused')
  })

  it('keeps the focus on Pause while the service is slow, and takes one press at a time', async () => {
    const { db, server, user } = renderApp('recording')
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
    const button = await screen.findByRole('button', { name: 'Pause recording' })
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

  it('keeps the focus on Pause with reduced motion too', async () => {
    const media = vi.spyOn(window, 'matchMedia').mockImplementation(
      (query: string) =>
        ({
          matches: query.includes('prefers-reduced-motion'),
          media: query,
          addEventListener: () => undefined,
          removeEventListener: () => undefined,
        }) as unknown as MediaQueryList,
    )
    try {
      const { user } = renderApp('recording')
      const button = await screen.findByRole('button', { name: 'Pause recording' })
      button.focus()
      await user.keyboard('{Enter}')
      expect(await screen.findByRole('button', { name: 'Resume recording' })).toHaveFocus()
    } finally {
      media.mockRestore()
    }
  })

  it('announces when a recording starts and stops', async () => {
    const { user } = renderApp('empty')
    await user.click(await sideButton('New recording'))
    const recorder = await screen.findByRole('region', { name: /^Recorder/ })
    await waitFor(() => expect(within(recorder).getByRole('status')).toHaveTextContent('Recording started'))
    await user.click(within(recorder).getByRole('button', { name: 'Stop' }))
    await waitFor(() => expect(within(recorder).getByRole('status')).toHaveTextContent('Recording stopped'))
  })

  it('lays nothing over the page while no recording runs, and moves focus to the page when one starts', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const start = await sideButton('New recording')
    expect(screen.queryByRole('region', { name: /^Recorder/ })).not.toBeInTheDocument()
    await user.click(start)
    await screen.findByRole('region', { name: /^Recorder/ })
    expect(screen.queryByRole('button', { name: 'New recording' })).not.toBeInTheDocument()
    expect(document.body).not.toHaveFocus()
  })

  it('keeps New recording in the top bar while the side menu is hidden, and out of Settings', async () => {
    const { user, db } = renderApp('default', '#/action-items')
    await user.click(await screen.findByRole('button', { name: 'Hide the side menu' }))
    await waitFor(() => expect(screen.queryByRole('navigation', { name: 'Meetings and settings' })).not.toBeInTheDocument())
    const start = await screen.findByRole('button', { name: 'New recording' })
    act(() => {
      window.location.hash = '#/settings'
    })
    await screen.findByRole('heading', { name: 'Settings', level: 1 })
    expect(start).not.toBeInTheDocument()
    act(() => {
      window.location.hash = '#/action-items'
    })
    await user.click(await screen.findByRole('button', { name: 'New recording' }))
    await waitFor(() => expect(db.recording).not.toBeNull())
  })

  it('starts a recording at once, with the defaults from the settings, and opens it', async () => {
    const { user, db } = renderApp('empty')
    await user.click(await sideButton('New recording'))
    await waitFor(() => expect(db.recording).not.toBeNull())
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    const meeting = db.meetings.at(-1)
    expect(meeting).toMatchObject({ space: db.settings.default_space, engine: db.settings.default_engine })
    await waitFor(() => expect(window.location.hash).toBe(`#/meetings/${meeting?.id}`))
  })

  it('sends a missing microphone to the recording settings', async () => {
    const { user } = renderApp('nomic')
    await user.click(await sideButton('More ways to start'))
    expect(screen.getAllByRole('menuitem').map((m) => m.textContent)).toEqual(OTHER_WAYS)
    await user.keyboard('{Escape}')
    await user.click(await screen.findByRole('button', { name: 'Microphone not available' }))
    expect(await screen.findByRole('heading', { name: 'Settings', level: 1 })).toBeInTheDocument()
    expect(window.location.hash).toBe('#/settings/recording')
    expect(screen.getByText(/No devices listed: No microphone was found/)).toBeInTheDocument()
  })

  it('saves notes automatically and shows when they are saved', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    await openNotes(user)
    const editor = await screen.findByRole('textbox', { name: 'Your notes' })
    await user.type(editor, 'Check the dry run')
    await screen.findByText('Saved')
    expect(db.meetings.find((m) => m.id === 1)?.note).toContain('Check the dry run')
  })

  it('creates a tag and assigns it', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    await user.click(await screen.findByRole('button', { name: /^(Add tags|Tags:)/ }))
    await user.type(screen.getByLabelText('Find or create a tag'), 'Retro')
    await user.click(screen.getByRole('button', { name: 'Create “Retro”' }))
    await waitFor(() => {
      const tag = db.tags.find((t) => t.name === 'Retro')
      expect(tag?.color).toBeNull()
      expect(db.meetings.find((m) => m.id === 1)?.tagIds).toContain(tag?.id)
    })
  })

  it('closes a box under its button when the keyboard goes on, and keeps what was typed', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const tags = await screen.findByRole('button', { name: /^Tags: / })
    await user.click(tags)
    const box = screen.getByRole('dialog', { name: 'Tags for this meeting' })
    await within(box).findAllByRole('checkbox')
    within(box).getAllByRole('checkbox').at(-1)?.focus()
    await user.tab()
    expect(box).not.toBeInTheDocument()
    // The focus went on, and was not pulled back.
    expect(document.body).not.toHaveFocus()
    expect(tags).not.toHaveFocus()

    await user.click(tags)
    tags.focus()
    expect(screen.getByRole('dialog', { name: 'Tags for this meeting' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog', { name: 'Tags for this meeting' })).not.toBeInTheDocument()
    expect(tags).toHaveFocus()

    await user.click(screen.getByRole('button', { name: /^Participants: / }))
    const name = within(screen.getByRole('dialog', { name: 'Participants' })).getByRole('textbox', { name: 'Name of Speaker 1' })
    await user.clear(name)
    await user.type(name, 'Zara')
    tags.focus()
    await waitFor(() => expect(db.meetings.find((m) => m.id === 1)?.speakers.some((s) => s.display_name === 'Zara')).toBe(true))
    expect(screen.queryByRole('dialog', { name: 'Participants' })).not.toBeInTheDocument()
  })

  it('keeps a box open while it holds a name that is not saved yet', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const tags = await screen.findByRole('button', { name: /^Tags: / })
    await user.click(screen.getByRole('button', { name: /^Participants: / }))
    const box = screen.getByRole('dialog', { name: 'Participants' })
    const add = within(box).getByRole('textbox', { name: 'Add a participant' })
    await user.type(add, 'Zara')
    await user.tab()
    tags.focus()
    await screen.findByRole('button', { name: /^Tags: / })
    expect(add).toHaveValue('Zara')
    expect(box).toBeInTheDocument()
    await user.type(add, '{Enter}')
    await waitFor(() => expect(add).toHaveValue(''))
    tags.focus()
    await waitFor(() => expect(box).not.toBeInTheDocument())
  })

  it('goes on to the next tag when one is taken away with the keyboard', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const pills = await screen.findByRole('list', { name: 'Tags' })
    const [first, second] = within(pills).getAllByRole('button')
    if (!first || !second) throw new Error('needs two tags')
    first.focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(first).not.toBeInTheDocument())
    expect(second).toHaveFocus()
    await waitFor(() => expect(second).not.toHaveAttribute('aria-disabled'))
    await user.keyboard('{Enter}')
    await waitFor(() => expect(second).not.toBeInTheDocument())
    expect(await screen.findByRole('button', { name: 'Add tags' })).toHaveFocus()
  })

  it('shows every meeting tag as a pill under the title, and the speakers to name in place', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (!meeting) throw new Error('no meeting 1')
    const names = meeting.tagIds.map((id) => db.tags.find((t) => t.id === id)?.name ?? '')
    const pills = await screen.findByRole('list', { name: 'Tags' })
    expect(within(pills).getAllByRole('listitem').map((item) => item.textContent).sort()).toEqual([...names].sort())

    await user.click(screen.getByRole('button', { name: /^Tags: / }))
    const popover = screen.getByRole('dialog', { name: 'Tags for this meeting' })
    for (const tag of db.tags.filter((t) => !meeting.tagIds.includes(t.id)).slice(0, 4 - names.length)) {
      await user.click(within(popover).getByRole('checkbox', { name: tag.name }))
    }
    await waitFor(() => expect(within(pills).getAllByRole('listitem')).toHaveLength(4))
    expect(within(pills).queryByText(/^\+\d/)).not.toBeInTheDocument()
    await user.keyboard('{Escape}')

    const removed = names[0] ?? ''
    await user.click(within(pills).getByRole('button', { name: `Remove tag ${removed}` }))
    await waitFor(() => expect(within(pills).getAllByRole('listitem')).toHaveLength(3))
    expect(within(pills).queryByText(removed)).not.toBeInTheDocument()

    const speakers = db.meetings.find((m) => m.id === 1)?.speakers ?? []
    expect(speakers.length).toBeGreaterThan(0)
    expect(screen.getByText('Participants', { selector: 'dt' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^Participants: / }))
    const panel = screen.getByRole('dialog', { name: 'Participants' })
    expect(within(panel).getAllByRole('listitem')).toHaveLength(speakers.length)
    expect(within(panel).queryByRole('button', { name: /^Rename/ })).not.toBeInTheDocument()
    const field = within(panel).getByRole('textbox', { name: 'Name of Speaker 1' })
    await user.type(field, ' and more')
    await user.keyboard('{Escape}')
    expect(field).toHaveValue('Speaker 1')
    expect(panel).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(panel).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Participants: / })).toHaveFocus()
  })

  it('filters by a tag picked from the search suggestions', async () => {
    const { user } = renderApp()
    await screen.findAllByText('Weekly sync: release planning')
    await user.type(screen.getByRole('searchbox', { name: 'Search meetings' }), 'vend')
    await user.click(await screen.findByRole('button', { name: 'Filter by the tag Vendor' }))
    const pill = await within(screen.getByRole('region', { name: 'Tags' })).findByRole('button', { name: /^Vendor/, pressed: true })
    expect(screen.getByRole('searchbox', { name: 'Search meetings' })).toHaveValue('')
    const list = screen.getByRole('region', { name: 'All meetings' })
    await waitFor(() => expect(within(list).queryByText('Weekly sync: release planning')).not.toBeInTheDocument())
    expect(within(list).getByText('Vendor demo: document search')).toBeInTheDocument()
    await user.click(pill)
    await within(list).findByText('Weekly sync: release planning')
  })

  it('filters by a tag clicked in the side menu and counts its meetings', async () => {
    const { user, db } = renderApp()
    await screen.findAllByText('Weekly sync: release planning')
    const tags = screen.getByRole('region', { name: 'Tags' })
    const row = (await within(tags).findAllByRole('button', { pressed: false }))[0]
    if (!row) throw new Error('no tag rows')
    const tag = db.tags.find((t) => row.textContent.startsWith(t.name))
    const tagged = db.meetings.filter((m) => tag && m.tagIds.includes(tag.id) && !m.archived_at).length
    expect(tagged).toBeGreaterThan(0)
    expect(row).toHaveAccessibleName(`${tag?.name} ${tagged} ${tagged === 1 ? 'meeting' : 'meetings'}`)
    await user.click(await within(tags).findByRole('button', { name: /^Show all/ }))
    expect(within(tags).getAllByRole('button', { pressed: false }).length).toBeGreaterThan(4)
    expect(row).toHaveAttribute('aria-pressed', 'false')
    await user.click(row)
    expect(row).toHaveAttribute('aria-pressed', 'true')
    expect(await screen.findByText(`${tagged} ${tagged === 1 ? 'meeting' : 'meetings'}`, { selector: 'span' })).toBeInTheDocument()
    await user.click(row)
    expect(await screen.findByText('Recent meetings')).toBeInTheDocument()
  })

  it('shows your notes in the place of the transcript, and remembers it', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const toggle = await screen.findByRole('button', { name: 'Notes' })
    expect(await screen.findByRole('complementary', { name: 'Transcript' })).toBeVisible()
    expect(screen.queryByRole('textbox', { name: 'Your notes' })).toBeNull()
    await user.click(toggle)
    expect(toggle).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('heading', { name: 'Summary' })).toBeVisible()
    expect(screen.getByRole('textbox', { name: 'Your notes' })).toHaveFocus()
    expect(screen.queryByRole('complementary', { name: 'Transcript' })).toBeNull()
    expect(localStorage.getItem('meetingnotes.notesBeside')).toBe('true')
    await user.click(screen.getByRole('button', { name: 'Close notes' }))
    expect(toggle).toHaveFocus()
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    expect(await screen.findByRole('complementary', { name: 'Transcript' })).toBeVisible()
    expect(localStorage.getItem('meetingnotes.notesBeside')).toBe('false')
  })

  it('closes a menu with Escape and gives focus back to its button', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const more = await screen.findByRole('button', { name: 'More actions' })
    await user.click(more)
    const menu = screen.getByRole('menu', { name: 'More actions' })
    expect(within(menu).getByRole('menuitem', { name: 'Copy' })).toHaveFocus()
    await user.keyboard('{ArrowDown}')
    expect(within(menu).getByRole('menuitem', { name: 'Export' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    expect(more).toHaveFocus()
  })

  it('copies a recording notice from the menu and from Settings', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
    await user.click(await screen.findByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: /Copy recording notice/ }))
    expect(writeText).toHaveBeenCalledWith(expect.stringMatching(/^I'd like to record this meeting/))
    expect(await screen.findByText('Recording notice copied')).toBeVisible()

    window.location.hash = '#/settings/recording'
    await user.click(await screen.findByRole('button', { name: 'Copy notice' }))
    expect(writeText).toHaveBeenCalledTimes(2)
    expect(await screen.findByText('Copied')).toBeVisible()
  })

  it('hides pending decisions while their meeting is waiting for deletion', async () => {
    const { user } = renderApp()
    const reviews = await screen.findByRole('region', { name: 'Decisions to go through' })
    const href = '#/meetings/1?tab=decisions'
    const link = within(reviews).getAllByRole('link').find((a) => a.getAttribute('href') === href)
    if (!link) throw new Error('missing meeting review')
    await user.click(link)
    await user.click(await screen.findByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
    await user.click(within(screen.getByRole('dialog', { name: 'Delete this meeting?' })).getByRole('button', { name: 'Delete' }))
    await screen.findByRole('link', { name: /^Latest meeting/ })
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument()
    expect(screen.queryAllByRole('link').some((a) => a.getAttribute('href') === href)).toBe(false)
  })

  it.each([
    ['nothing in a decision log', [], ''],
    ['one decision, agreed and then changed', [7, 7], ' So does its decision in the decision log.'],
    ['two decisions', [7, 8], ' So do its 2 decisions in the decision log.'],
  ])('says what a delete leaves, with %s', async (_, decisionIds, logged) => {
    const { user, db } = renderApp('default', '#/meetings/5')
    const meeting = db.meetings.find((m) => m.id === 5)
    if (!meeting) throw new Error('no meeting 5')
    // Not in a series any more: what it has put in a log stays there.
    meeting.series_id = null
    db.decisions = [...new Set(decisionIds)].map((id) => ({
      id,
      series_id: 1,
      number: id,
      title: 'Move the export',
      status: 'agreed',
      versions: decisionIds.flatMap((of, i) =>
        of === id
          ? [{ id: i + 1, decision_id: id, meeting_id: 5, kind: 'agreed' as const, text: 'Move the export', person: null, decided_on: '2026-12-01', number: id, series_id: 1 }]
          : [],
      ),
    }))
    await user.click(await screen.findByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
    const question = screen.getByRole('dialog', { name: 'Delete this meeting?' })
    await waitFor(() => expect(within(question).getByText(/^What you exported/)).toHaveTextContent(new RegExp(`stays\\.${logged}$`)))
  })

  it('deletes a meeting after confirmation, with Undo before it is sent', async () => {
    const { user, db } = renderApp('default', '#/meetings/5')
    const more = await screen.findByRole('button', { name: 'More actions' })
    await user.click(more)
    await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
    const confirm = screen.getByRole('dialog', { name: 'Delete this meeting?' })
    expect(within(confirm).getByRole('button', { name: 'Cancel' })).toHaveFocus()
    await user.click(within(confirm).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(window.location.hash).toBe('#/'))
    const toast = screen.getByText(/deleted\.$/).closest('[role="status"]')
    if (!(toast instanceof HTMLElement)) throw new Error('no toast')
    const title = db.meetings.find((m) => m.id === 5)?.title ?? ''
    const list = screen.getByRole('region', { name: 'All meetings' })
    expect(within(list).queryByText(title)).not.toBeInTheDocument()

    await user.click(within(toast).getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(window.location.hash).toBe('#/meetings/5'))
    expect(await within(list).findByText(title)).toBeInTheDocument()
    expect(db.meetings.some((m) => m.id === 5)).toBe(true)

    await user.click(await screen.findByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
    await user.click(within(screen.getByRole('dialog', { name: 'Delete this meeting?' })).getByRole('button', { name: 'Delete' }))
    expect(db.meetings.some((m) => m.id === 5)).toBe(true)
    // Closing the app sends what waits.
    await window.meetingNotes?.flushNotes()
    expect(db.meetings.some((m) => m.id === 5)).toBe(false)
  })

  it('keeps a meeting waiting for deletion hidden when Back leads to it', async () => {
    const { user } = renderApp('default', '#/meetings/5')
    await user.click(await screen.findByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
    await user.click(within(screen.getByRole('dialog', { name: 'Delete this meeting?' })).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(window.location.hash).toBe('#/'))
    window.location.hash = '#/meetings/5'
    await waitFor(() => expect(window.location.hash).toBe('#/meetings/5'))
    expect(await screen.findByRole('region', { name: 'Start' })).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'Your notes' })).not.toBeInTheDocument()
  })

  it('remembers whether the transcript is open', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const toggle = await screen.findByRole('button', { name: 'Transcript' })
    expect(toggle).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('complementary', { name: 'Transcript' })).toBeInTheDocument()
    await user.click(toggle)
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByRole('complementary', { name: 'Transcript' })).not.toBeInTheDocument()
    stop?.()
    renderApp('default', '#/meetings/1')
    expect(await screen.findByRole('button', { name: 'Transcript' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('moves the transcript out before it is gone, and back in when it is opened again on the way', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const toggle = await screen.findByRole('button', { name: 'Transcript' })
    const panel = () => document.querySelector('aside[aria-label="Transcript"]')
    await user.click(toggle)
    expect(panel()).toHaveAttribute('inert')
    await user.click(toggle)
    expect(panel()).not.toHaveAttribute('inert')
    await user.click(toggle)
    await waitFor(() => expect(panel()).not.toBeInTheDocument())

    // Another meeting takes its panel along at once.
    await user.click(toggle)
    window.location.hash = '#/'
    await waitFor(() => expect(panel()).not.toBeInTheDocument())
  })

  it('closes only the remove question on Escape, and keeps the participants open', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    await user.click(await screen.findByRole('button', { name: /^Participants: / }))
    const panel = screen.getByRole('dialog', { name: 'Participants' })
    await user.click(within(panel).getByRole('button', { name: 'Remove Speaker 2' }))
    expect(await screen.findByRole('dialog', { name: /^Remove/ })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog', { name: /^Remove/ })).not.toBeInTheDocument())
    expect(screen.getByRole('dialog', { name: 'Participants' })).toBeInTheDocument()
  })

  it('shows a name given under Participants in the transcript', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const input = (await openParticipants(user)).getByRole('textbox', { name: 'Name of Speaker 1' })
    await user.clear(input)
    await user.type(input, 'Product owner{Enter}')
    await waitFor(() =>
      expect(db.meetings.find((m) => m.id === 1)?.speakers.find((s) => s.label === 'Speaker 1')?.display_name).toBe(
        'Product owner',
      ),
    )
    const transcript = screen.getByRole('complementary', { name: 'Transcript' })
    expect((await within(transcript).findAllByText('Product owner')).length).toBeGreaterThan(1)
  })

  it('adds a participant by hand, and makes two speakers one when they get the same name', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    await user.click(await screen.findByRole('button', { name: /^Participants: / }))
    const panel = screen.getByRole('dialog', { name: 'Participants' })
    await user.type(within(panel).getByRole('textbox', { name: 'Add a participant' }), 'Kari{Enter}')
    expect(await within(panel).findByDisplayValue('Kari')).toBeInTheDocument()
    expect(meeting?.speakers.find((s) => s.display_name === 'Kari')?.added).toBe(true)

    // Speaker 1 was Kari all along: her lines go to the one name, and one row is left.
    const field = within(panel).getByRole('textbox', { name: 'Name of Speaker 1' })
    await user.clear(field)
    await user.type(field, 'Kari{Enter}')
    await waitFor(() => expect(meeting?.speakers.some((s) => s.label === 'Speaker 1')).toBe(false))
    expect(meeting?.segments.some((s) => s.speaker === 'Speaker 1')).toBe(false)
    await waitFor(() => expect(within(panel).getAllByDisplayValue('Kari')).toHaveLength(1))

    // Someone added by hand goes without a question.
    await user.type(within(panel).getByRole('textbox', { name: 'Add a participant' }), 'Ola{Enter}')
    await user.click(await within(panel).findByRole('button', { name: 'Remove Ola' }))
    await waitFor(() => expect(within(panel).queryByDisplayValue('Ola')).not.toBeInTheDocument())
    expect(screen.queryByRole('dialog', { name: /^Remove/ })).not.toBeInTheDocument()
  })

  it('removes a speaker after asking, and puts its lines under others', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    expect(meeting?.segments.some((s) => s.speaker === 'Speaker 1')).toBe(true)
    const people = (await openParticipants(user)).getByRole('list', { name: 'Participants' })
    await user.click(within(people).getByRole('button', { name: 'Remove Speaker 1' }))
    const dialog = screen.getByRole('dialog', { name: 'Remove “Speaker 1”?' })
    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(within(people).queryByRole('button', { name: 'Remove Speaker 1' })).not.toBeInTheDocument())
    expect(meeting?.speakers.some((s) => s.label === 'Speaker 1')).toBe(false)
    expect(meeting?.segments.some((s) => s.speaker === 'Speaker 1')).toBe(false)
  })

  it('removes one speaker after asking, and never the user or “others”', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const people = (await openParticipants(user)).getByRole('list', { name: 'Participants' })
    await user.click(within(people).getByRole('button', { name: 'Remove Speaker 2' }))
    expect(screen.queryByRole('button', { name: 'Remove me' })).not.toBeInTheDocument()
    const dialog = screen.getByRole('dialog', { name: 'Remove “Speaker 2”?' })
    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(db.meetings.find((m) => m.id === 1)?.speakers.map((s) => s.label)).toEqual(['me', 'Speaker 1', 'others']))
    await waitFor(() => expect(within(people).queryByRole('button', { name: 'Remove Speaker 2' })).not.toBeInTheDocument())
    // The keyboard goes on to who has the place now, not back to the start of the page.
    await waitFor(() => expect(within(people).getByRole('textbox', { name: 'Name of others' })).toHaveFocus())
    expect(screen.queryByRole('button', { name: 'Remove others' })).not.toBeInTheDocument()
    expect(within(people).getByRole('button', { name: 'Remove Speaker 1' })).toBeInTheDocument()
  })

  it('saves a setting when the field is left and shows it saved', async () => {
    const { user, db } = renderApp('default', '#/settings/retention')
    const input = await screen.findByLabelText('Hours to keep audio')
    await user.clear(input)
    await user.type(input, '12')
    await user.tab()
    await within(screen.getByRole('region', { name: 'Audio retention' })).findByText('Saved')
    expect(db.settings.audio_retention_hours).toBe(12)
  })

  it('saves a choice at once', async () => {
    const { user, db } = renderApp('default', '#/settings/recording')
    await user.selectOptions(await screen.findByLabelText('Stop when the computer has been silent'), '10')
    await within(screen.getByRole('region', { name: 'Recording' })).findByText('Saved')
    expect(db.settings.stop_after_silence_min).toBe(10)
  })

  it('says so when the computer audio is not being recorded', async () => {
    const { db } = renderApp('recording', '#/meetings/9')
    if (db.recording) db.recording.systemSilent = true
    expect(
      await screen.findByText('Microphone only: computer audio is not being recorded'),
    ).toBeInTheDocument()
    expect(screen.getByRole('region', { name: /^Recorder/ })).toHaveAccessibleName(
      'Recorder: Microphone only: computer audio is not being recorded',
    )
  })

  it('gathers several deletes in one toast, and Undo brings them all back', async () => {
    const { user, db } = renderApp('default', '#/meetings/5')
    const remove = async () => {
      await user.click(await screen.findByRole('button', { name: 'More actions' }))
      await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
      await user.click(within(screen.getByRole('dialog', { name: 'Delete this meeting?' })).getByRole('button', { name: 'Delete' }))
    }
    await remove()
    await waitFor(() => expect(window.location.hash).toBe('#/'))
    window.location.hash = '#/meetings/4'
    await remove()
    const toast = await screen.findByText('2 meetings deleted.')
    const region = toast.closest<HTMLElement>('[role="status"]')
    if (!region) throw new Error('no toast')
    const undo = within(region).getByRole('button', { name: 'Undo' })
    await user.click(undo)
    expect(screen.queryByText(/deleted\.$/)).not.toBeInTheDocument()
    // The toast had focus; it now rests on the page, not on a hidden node.
    expect(screen.getByRole('main')).toHaveFocus()
    const list = screen.getByRole('region', { name: 'All meetings' })
    expect(await within(list).findByText('Kaffeprat om flytting')).toBeInTheDocument()
    await window.meetingNotes?.flushNotes()
    expect(db.meetings.some((m) => m.id === 4)).toBe(true)
    expect(db.meetings.some((m) => m.id === 5)).toBe(true)
  })

  it('moves focus into the narrow sidebar and back to its button', async () => {
    const media = mockWidth(760)
    try {
      const { user } = renderApp('default', '#/')
      const show = await screen.findByRole('button', { name: 'Show meetings' })
      expect(show).toHaveAttribute('aria-expanded', 'false')
      await user.click(show)
      expect(show).toHaveAttribute('aria-expanded', 'true')
      expect(screen.getByRole('searchbox', { name: 'Search meetings' })).toHaveFocus()
      expect(document.getElementById('main')).toHaveAttribute('inert')
      await user.keyboard('{Escape}')
      expect(show).toHaveAttribute('aria-expanded', 'false')
      expect(document.getElementById('main')).not.toHaveAttribute('inert')
      expect(show).toHaveFocus()

      await user.click(show)
      await user.click(screen.getByRole('button', { name: 'Meetings' }))
      expect(show).toHaveAttribute('aria-expanded', 'false')
      expect(show).toHaveFocus()

      await user.click(show)
      const list = screen.getByRole('region', { name: 'All meetings' })
      await user.click(await within(list).findByRole('button', { name: /^Weekly sync/ }))
      await waitFor(() => expect(window.location.hash).toBe('#/meetings/1'))
      const button = await screen.findByRole('button', { name: 'Show meetings' })
      expect(button).toHaveAttribute('aria-expanded', 'false')
      expect([button, screen.getByRole('main')]).toContain(document.activeElement)
    } finally {
      media.mockRestore()
    }
  })

  it('never shows the sidebar and the transcript overlay at once', async () => {
    const media = mockWidth(760)
    try {
      const { user } = renderApp('default', '#/meetings/1')
      const toggle = await screen.findByRole('button', { name: 'Transcript' })
      expect(screen.queryByRole('complementary', { name: 'Transcript' })).not.toBeInTheDocument()
      await user.click(toggle)
      expect(await screen.findByRole('complementary', { name: 'Transcript' })).toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: 'Show meetings' }))
      expect(screen.queryByRole('complementary', { name: 'Transcript' })).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Show meetings' })).toHaveAttribute('aria-expanded', 'true')
    } finally {
      media.mockRestore()
    }
  })

  it('opens the overlay transcript closed, and closes it with Escape or a click outside', async () => {
    const media = mockWidth(1000)
    try {
      const { user } = renderApp('default', '#/meetings/1')
      const toggle = await screen.findByRole('button', { name: 'Transcript' })
      expect(screen.queryByRole('complementary', { name: 'Transcript' })).not.toBeInTheDocument()
      await user.click(toggle)
      const drawer = await screen.findByRole('complementary', { name: 'Transcript' })
      await waitFor(() => expect(within(drawer).getByRole('button', { name: 'Close the transcript' })).toHaveFocus())

      await user.keyboard('{Escape}')
      expect(screen.queryByRole('complementary', { name: 'Transcript' })).not.toBeInTheDocument()
      expect(toggle).toHaveFocus()

      await user.click(toggle)
      await screen.findByRole('complementary', { name: 'Transcript' })
      await user.click(screen.getByRole('heading', { level: 1, name: /^Weekly sync/ }))
      expect(screen.queryByRole('complementary', { name: 'Transcript' })).not.toBeInTheDocument()
    } finally {
      media.mockRestore()
    }
  })

  it('keeps the front page while a search finds nothing', async () => {
    renderApp('default', '#/?q=zebra')
    expect(await screen.findByText(/No meetings match/)).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Start' })).toBeInTheDocument()
  })

  it('makes the meeting list one Tab stop and moves with the arrow keys', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const list = screen.getByRole('region', { name: 'All meetings' })
    const selected = await within(list).findByRole('button', { name: /^Weekly sync/ })
    const rows = within(list).getAllByRole('button')
    expect(rows.filter((row) => row.tabIndex === 0)).toEqual([selected])

    selected.focus()
    await user.keyboard('{ArrowDown}')
    const next = rows[rows.indexOf(selected) + 1]
    expect(next).toHaveFocus()
    expect(next).toHaveAttribute('tabindex', '0')
    expect(selected).toHaveAttribute('tabindex', '-1')
    await user.keyboard('{End}')
    expect(rows.at(-1)).toHaveFocus()
    await user.keyboard('{Home}')
    expect(rows[0]).toHaveFocus()
    await user.keyboard('{ArrowUp}')
    expect(rows[0]).toHaveFocus()
    await user.keyboard('{End}{Enter}')
    await waitFor(() => expect(window.location.hash).not.toBe('#/meetings/1'))
  })

  it('does not save a number outside its range, and says why', async () => {
    const { user, db } = renderApp('default', '#/settings/retention')
    const hours = await screen.findByLabelText('Hours to keep audio')
    const before = db.settings.audio_retention_hours
    await user.clear(hours)
    await user.type(hours, '99')
    expect(hours).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByText(/Not saved\.$/)).toBeInTheDocument()
    await user.tab()
    await new Promise((resolve) => setTimeout(resolve, 300))
    expect(db.settings.audio_retention_hours).toBe(before)
    await user.clear(hours)
    await user.type(hours, '12')
    expect(hours).not.toHaveAttribute('aria-invalid')
    await user.tab()
    await waitFor(() => expect(db.settings.audio_retention_hours).toBe(12))
  })

  it('saves after how many silent minutes a call recording stops', async () => {
    const { user, db } = renderApp('default', '#/settings/recording')
    const stop = await screen.findByLabelText('Stop when the computer has been silent')
    expect(stop).toHaveValue('0')
    await user.selectOptions(stop, 'After 10 minutes')
    await waitFor(() => expect(db.settings.stop_after_silence_min).toBe(10))
  })

  it('turns noticing calls off', async () => {
    const { user, db } = renderApp('default', '#/settings/recording')
    const ask = await screen.findByRole('checkbox', { name: 'Ask when a call starts or ends' })
    expect(ask).toBeChecked()
    expect(screen.queryByRole('list', { name: 'Never ask for' })).toBeNull()
    await user.click(ask)
    await waitFor(() => expect(db.settings.notice_calls).toBe(false))
  })

  it('takes a program off the list of those it never asks for, and keeps the keyboard in the section', async () => {
    const { user, db } = renderApp('default', '#/settings/recording')
    db.settings.calls_left_alone = ['Discord', 'Google Chrome']
    const list = await screen.findByRole('list', { name: 'Never ask for' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(2)
    await user.click(within(list).getByRole('button', { name: 'Ask for Discord again' }))
    await waitFor(() => expect(db.settings.calls_left_alone).toEqual(['Google Chrome']))
    expect(screen.getByRole('checkbox', { name: 'Ask when a call starts or ends' })).toHaveFocus()
  })

  it('shows a program that was left alone in the question window, and keeps it when another one is taken off', async () => {
    const { user, db } = renderApp('default', '#/settings/recording')
    db.settings.calls_left_alone = ['Discord']
    db.callQuestion = { kind: 'record', call_id: 1, program: 'Zoom' }
    const list = await screen.findByRole('list', { name: 'Never ask for' })
    // What the service does with the answer. The question itself is in another window.
    await new Promise((resolve) => setTimeout(resolve, 1200))
    db.settings = { ...db.settings, calls_left_alone: ['Discord', 'Zoom'] }
    db.callQuestion = null
    expect(await within(list).findByText('Zoom', {}, { timeout: 4000 })).toBeInTheDocument()
    await user.click(within(list).getByRole('button', { name: 'Ask for Discord again' }))
    await waitFor(() => expect(db.settings.calls_left_alone).toEqual(['Zoom']))
  })

  it('names a silent-minutes value that is not one of the choices', async () => {
    const { db } = renderApp('default', '#/settings/recording')
    db.settings.stop_after_silence_min = 45
    const stop = await screen.findByLabelText('Stop when the computer has been silent')
    expect(within(stop).getByRole('option', { name: 'After 45 minutes', selected: true })).toBeInTheDocument()
  })
})

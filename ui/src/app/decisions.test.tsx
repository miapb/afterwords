import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { MOCK_CONNECTION } from '../api/connection'
import { resetClient } from '../api/client'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { openTab } from './openTab'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'
import { SIDEBAR_OVERLAY_QUERY } from '../features/sidebar/sidebarToggle'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

function renderApp(hash: string, prepare?: (db: ReturnType<typeof createMockServer>['db']) => void) {
  const { server, db } = createMockServer('default')
  prepare?.(db)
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

const block = () => screen.getByRole('region', { name: 'Decisions' })
const EXPORT_LINE = 'The export dialog moves to the next release.'
const MIGRATION_LINE = 'The note migration runs in week 1, before any new features.'

describe('the decision log on a meeting', () => {
  it('lists a meeting with unanswered decisions on the front page until they are answered', async () => {
    const { user } = renderApp('#/')
    const section = await screen.findByRole('region', { name: 'Decisions to go through' })
    const mine = () => within(section).queryAllByRole('link').find((a) => a.getAttribute('href') === '#/meetings/1?tab=decisions')
    const link = mine()
    expect(link).toHaveTextContent('2 found · no series yet')
    if (!link) return
    await user.click(link)
    await screen.findByRole('region', { name: 'Decisions' })
    const first = await within(block()).findByRole('group', { name: EXPORT_LINE })
    await user.click(within(first).getByRole('button', { name: 'Add to the log' }))
    expect(screen.getByRole('menuitem', { name: 'New series…' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(within(first).getByRole('button', { name: 'Not a decision' }))
    const second = within(block()).getByRole('group', { name: MIGRATION_LINE })
    await user.click(within(second).getByRole('button', { name: 'Not a decision' }))
    // Wait until both answers are saved before going back, so the front page reads the new state.
    await within(block()).findByRole('button', { name: `Ask again about: ${MIGRATION_LINE}` })
    await within(block()).findByRole('button', { name: `Ask again about: ${EXPORT_LINE}` })
    window.location.hash = '#/'
    await screen.findByRole('heading', { name: 'Your action items' })
    const links = () => screen.queryAllByRole('link').map((a) => a.getAttribute('href'))
    await waitFor(() => {
      expect(links()).toContain('#/meetings/1')
      expect(links()).not.toContain('#/meetings/1?tab=decisions')
    })
  })

  it('says how many meetings have unanswered decisions, and shows them all when asked', async () => {
    const { user, db, server } = renderApp('#/')
    const waiting = db.meetings
      .filter((m) => !m.archived_at)
      .slice(0, 6)
      .map((m) => ({ meeting_id: m.id, title: m.title, started_at: m.started_at, series_id: null, count: 1 }))
    server.use(http.get(`${MOCK_CONNECTION.baseUrl}/decisions/pending`, () => HttpResponse.json(waiting)))
    const section = await screen.findByRole('region', { name: 'Decisions to go through' })
    const button = await within(section).findByRole('button', { name: 'Show all 6 meetings' })
    expect(within(section).getAllByRole('link')).toHaveLength(4)
    expect(button).toHaveAttribute('aria-expanded', 'false')
    await user.click(button)
    expect(within(section).getAllByRole('link')).toHaveLength(6)
    await user.click(within(section).getByRole('button', { name: 'Show fewer' }))
    expect(within(section).getAllByRole('link')).toHaveLength(4)
  })

  it('asks for a series first, then logs the lines the person confirms', async () => {
    const { user, db } = renderApp('#/meetings/1')
    await openTab(user, 'Decisions')
    expect(within(block()).getByText(/^Choose a series/)).toBeInTheDocument()
    // The series is set under the title; the tab has no picker of its own.
    expect(within(block()).queryByRole('button', { name: /^Series:/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Series: none' }))
    await user.click(screen.getByRole('menuitem', { name: 'New series…' }))
    await user.type(screen.getByRole('textbox', { name: 'Name of the series' }), 'Customer X{Enter}')
    await screen.findByRole('button', { name: 'Series: Customer X' })
    expect(db.meetings.find((m) => m.id === 1)?.series_id).toBe(db.series[0]?.id)

    const first = await within(block()).findByRole('group', { name: EXPORT_LINE })
    expect(
      within(block()).getByText('Nothing yet. New decisions go in by themselves after a summary; changes wait for you.'),
    ).toBeInTheDocument()
    expect(within(first).getByRole('combobox', { name: 'About' })).toHaveValue('')
    await user.click(within(first).getByRole('button', { name: 'Add to the log' }))
    await within(block()).findByRole('button', { name: `Remove from the log: ${EXPORT_LINE}` })
    await waitFor(() => expect(within(block()).getByRole('group', { name: MIGRATION_LINE })).toHaveFocus())
    expect(within(block()).getByRole('status')).toHaveTextContent(`Added to the log: ${EXPORT_LINE}`)
    expect(db.decisions.map((d) => [d.number, d.status, d.title])).toEqual([[1, 'agreed', EXPORT_LINE]])

    await user.click(within(block()).getByRole('button', { name: `Edit: ${EXPORT_LINE}` }))
    await user.type(within(block()).getByRole('textbox', { name: 'Decision' }), ' Again.')
    await user.click(within(block()).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(within(block()).getByRole('button', { name: `Edit: ${EXPORT_LINE} Again.` })).toHaveFocus())
    expect(db.decisions[0]?.title).toBe(`${EXPORT_LINE} Again.`)
    await user.click(within(block()).getByRole('button', { name: `Edit: ${EXPORT_LINE} Again.` }))
    await user.clear(within(block()).getByRole('textbox', { name: 'Decision' }))
    await user.type(within(block()).getByRole('textbox', { name: 'Decision' }), EXPORT_LINE)
    await user.click(within(block()).getByRole('button', { name: 'Save' }))
    await within(block()).findByRole('button', { name: `Remove from the log: ${EXPORT_LINE}` })

    const second = within(block()).getByRole('group', { name: MIGRATION_LINE })
    await user.click(within(second).getByRole('button', { name: 'Not a decision' }))
    await user.click(await within(block()).findByRole('button', { name: `Ask again about: ${MIGRATION_LINE}` }))
    await within(block()).findByRole('group', { name: MIGRATION_LINE })

    await user.click(within(block()).getByRole('button', { name: `Remove from the log: ${EXPORT_LINE}` }))
    await waitFor(() => expect(within(block()).queryByRole('button', { name: `Remove from the log: ${EXPORT_LINE}` })).not.toBeInTheDocument())
    expect(within(within(block()).getByRole('group', { name: EXPORT_LINE })).getByRole('button', { name: 'Add to the log' })).toBeInTheDocument()
    expect(db.decisions).toHaveLength(0)
  })

  it('suggests the earlier decision a line changes, and adds one typed by hand', async () => {
    const { user, db } = renderApp('#/meetings/1', (db) => {
      db.series.push({ id: 900, name: 'Release', kind: 'other' })
      const meeting = db.meetings.find((m) => m.id === 1)
      if (meeting) meeting.series_id = 900
      db.decisions.push({
        id: 901,
        series_id: 900,
        number: 1,
        title: 'The export dialog ships in the March release.',
        status: 'agreed',
        versions: [
          { id: 902, decision_id: 901, meeting_id: 2, kind: 'agreed', text: 'The export dialog ships in the March release.', person: null, decided_on: '2026-11-20', number: 1, series_id: 900 },
        ],
      })
    })
    await openTab(user, 'Decisions')
    const line = await within(block()).findByRole('group', { name: EXPORT_LINE })
    expect(within(line).getByText('Looks like a change to D-1 The export dialog ships in the March release.')).toBeInTheDocument()
    await waitFor(() => expect(within(line).getByRole('combobox', { name: 'About' })).toHaveValue('901'))
    expect(within(line).getByRole('combobox', { name: 'What happened to it' })).toHaveValue('changed')
    await user.click(within(line).getByRole('button', { name: 'Add to the log' }))
    await waitFor(() => expect(db.decisions[0]?.status).toBe('changed'))
    expect(db.decisions[0]?.versions.map((v) => v.kind)).toEqual(['changed', 'agreed'])

    await user.click(within(block()).getByRole('button', { name: 'Add decision' }))
    const form = within(block()).getByRole('form', { name: 'Add a decision' })
    await user.type(within(form).getByRole('textbox', { name: 'What was decided' }), 'The export dialog is cancelled.')
    await user.type(within(form).getByRole('textbox', { name: 'Who decided (optional)' }), 'Kari')
    await user.selectOptions(within(form).getByRole('combobox', { name: 'About' }), '901')
    await user.selectOptions(within(form).getByRole('combobox', { name: 'What happened to it' }), 'dropped')
    await user.click(within(form).getByRole('button', { name: 'Add to the log' }))
    await waitFor(() => expect(db.decisions[0]?.status).toBe('dropped'))
    expect(db.decisions[0]?.versions[0]).toMatchObject({ kind: 'dropped', person: 'Kari', meeting_id: 1 })
    expect(within(block()).queryByRole('form')).not.toBeInTheDocument()
  })
})

describe('a found line with an answer', () => {
  const inSeries = (db: ReturnType<typeof createMockServer>['db']) => {
    db.series.push({ id: 900, name: 'Release', kind: 'other' })
    const meeting = db.meetings.find((m) => m.id === 1)
    if (meeting) meeting.series_id = 900
  }

  it('goes on to the next line after an answer, and says what happened', async () => {
    const { user } = renderApp('#/meetings/1?tab=decisions')
    const first = await screen.findByRole('group', { name: EXPORT_LINE })
    within(first).getByRole('button', { name: 'Not a decision' }).focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(screen.getByRole('group', { name: MIGRATION_LINE })).toHaveFocus())
    expect(within(block()).getByRole('status')).toHaveTextContent(`Not a decision: ${EXPORT_LINE}`)

    within(screen.getByRole('group', { name: MIGRATION_LINE })).getByRole('button', { name: 'Not a decision' }).focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(within(block()).getByRole('heading', { name: 'Decisions' })).toHaveFocus())

    within(block()).getByRole('button', { name: `Ask again about: ${EXPORT_LINE}` }).focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(screen.getByRole('group', { name: EXPORT_LINE })).toHaveFocus())
    expect(within(block()).getByRole('status')).toHaveTextContent(`To go through again: ${EXPORT_LINE}`)
  })

  it('is shown once: in the log, or as not added to it', async () => {
    const { user } = renderApp('#/meetings/1', inSeries)
    await openTab(user, 'Decisions')
    const first = await within(block()).findByRole('group', { name: EXPORT_LINE })
    expect(within(block()).queryByRole('heading', { name: 'Not added to the log' })).not.toBeInTheDocument()
    await user.click(within(first).getByRole('button', { name: 'Add to the log' }))
    await within(block()).findByRole('button', { name: `Remove from the log: ${EXPORT_LINE}` })
    expect(within(block()).getAllByText(EXPORT_LINE)).toHaveLength(1)
    // The other line still waits.
    expect(within(block()).getByRole('heading', { name: 'Found in the summary' })).toBeInTheDocument()

    await user.click(within(block()).getByRole('button', { name: 'Same as before' }))
    const undo = await within(block()).findByRole('button', { name: `Ask again about: ${MIGRATION_LINE}` })
    expect(within(block()).getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual([
      'In the log from this meeting',
      'Not added to the log',
    ])
    expect(within(block()).getAllByText(MIGRATION_LINE)).toHaveLength(1)
    expect(undo.closest('li')).toHaveTextContent('Same as before')

    await user.click(undo)
    await within(block()).findByRole('group', { name: MIGRATION_LINE })
    expect(within(block()).queryByRole('heading', { name: 'Not added to the log' })).not.toBeInTheDocument()
  })

  it('waits again, in the words of the summary, when its edited decision leaves the log', async () => {
    const { user } = renderApp('#/meetings/1', inSeries)
    await openTab(user, 'Decisions')
    const line = await within(block()).findByRole('group', { name: EXPORT_LINE })
    await user.click(within(line).getByRole('button', { name: 'Add to the log' }))
    await user.click(await within(block()).findByRole('button', { name: `Edit: ${EXPORT_LINE}` }))
    await user.clear(within(block()).getByRole('textbox', { name: 'Decision' }))
    await user.type(within(block()).getByRole('textbox', { name: 'Decision' }), 'Export waits.')
    await user.click(within(block()).getByRole('button', { name: 'Save' }))
    const remove = await within(block()).findByRole('button', { name: 'Remove from the log: Export waits.' })
    expect(within(block()).queryByText(EXPORT_LINE)).not.toBeInTheDocument()
    await user.click(remove)
    await within(block()).findByRole('group', { name: EXPORT_LINE })
    expect(within(block()).queryByText('Export waits.')).not.toBeInTheDocument()
  })

  it('stays in sight in a meeting taken out of its series', async () => {
    const { user, db } = renderApp('#/meetings/1', inSeries)
    await openTab(user, 'Decisions')
    const line = await within(block()).findByRole('group', { name: EXPORT_LINE })
    await user.click(within(line).getByRole('button', { name: 'Add to the log' }))
    await within(block()).findByRole('button', { name: `Remove from the log: ${EXPORT_LINE}` })
    await user.click(screen.getByRole('button', { name: 'Series: Release' }))
    await user.click(screen.getByRole('menuitemradio', { name: 'No series' }))
    await within(block()).findByText(/^Choose a series/)
    expect(db.meetings.find((m) => m.id === 1)?.series_id).toBeNull()
    expect(within(block()).getAllByText(EXPORT_LINE)).toHaveLength(1)
    expect(within(block()).getByText('In the log of the series the meeting was in before.')).toBeInTheDocument()
  })
})

describe('a line that waits', () => {
  it.each([1, 61])('says when the engine has not compared it with every one of %i earlier decisions', async (count) => {
    const { user } = renderApp('#/meetings/1', (db) => {
      db.series.push({ id: 900, name: 'Release', kind: 'other' })
      const meeting = db.meetings.find((m) => m.id === 1)
      if (meeting) meeting.series_id = 900
      for (let n = 1; n <= count; n++) {
        db.decisions.push({
          id: 1000 + n,
          series_id: 900,
          number: n,
          title: `Room ${String(n)} gets a lamp.`,
          status: 'agreed',
          versions: [
            { id: 2000 + n, decision_id: 1000 + n, meeting_id: null, kind: 'agreed', text: `Room ${String(n)} gets a lamp.`, person: null, decided_on: '2026-11-20', number: n, series_id: 900 },
          ],
        })
      }
    })
    await openTab(user, 'Decisions')
    const line = await within(block()).findByRole('group', { name: EXPORT_LINE })
    expect(within(line).getByText(/^The summary engine has not compared this with every earlier decision/)).toBeInTheDocument()
    await user.click(within(line).getByRole('button', { name: 'Not a decision' }))
    await within(block()).findByRole('button', { name: `Ask again about: ${EXPORT_LINE}` })
    // The other found line still says it.
    expect(within(block()).getAllByText(/^The summary engine has not compared this with every earlier decision/)).toHaveLength(1)
  })
})

describe('the decision log page', () => {
  const withLog = (db: ReturnType<typeof createMockServer>['db']) => {
    db.series.push({ id: 900, name: 'Customer X', kind: 'other' }, { id: 910, name: 'Board', kind: 'other' })
    const first = { id: 902, decision_id: 901, meeting_id: 2, meeting_title: 'Customer sync', kind: 'agreed' as const, text: 'Delivery by 20 December.', person: 'Kari', decided_on: '2026-11-20', number: 1, series_id: 900 }
    const second = { ...first, id: 903, meeting_id: 1, kind: 'changed' as const, text: 'Delivery by 15 January.', person: null, decided_on: '2026-12-04' }
    const other = { ...first, id: 905, decision_id: 904, text: 'We keep the weekly meeting.', person: null, number: 2 }
    db.decisions.push(
      { id: 901, series_id: 900, number: 1, title: 'Delivery by 20 December.', status: 'changed', versions: [second, first] },
      { id: 904, series_id: 900, number: 2, title: 'We keep the weekly meeting.', status: 'agreed', versions: [other] },
    )
  }

  it('adds a decision by hand, with no meeting behind it', async () => {
    const { user, db } = renderApp('#/decisions/900', withLog)
    await user.click(await screen.findByRole('button', { name: 'Add decision' }))
    await user.type(screen.getByRole('textbox', { name: 'What was decided' }), 'Reports are sent as PDF only.')
    const day = screen.getByLabelText('Decided on')
    await user.clear(day)
    await user.type(day, '2026-11-28')
    await user.click(screen.getByRole('button', { name: 'Add to the log' }))
    await waitFor(() => expect(db.decisions.some((d) => d.title === 'Reports are sent as PDF only.')).toBe(true))
    const added = db.decisions.find((d) => d.title === 'Reports are sent as PDF only.')?.versions[0]
    expect([added?.meeting_id, added?.decided_on]).toEqual([null, '2026-11-28'])
    expect(await screen.findByText('Reports are sent as PDF only.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Add decision' })).toBeInTheDocument()
  })

  it('shows each decision as it stands, with its history and a kind that can be corrected', async () => {
    const { user, db } = renderApp('#/decisions/900', withLog)
    expect(await screen.findByText('2 decisions · 1 changed · 0 dropped · 2 meetings')).toBeInTheDocument()
    const cards = screen.getAllByRole('button', { expanded: false }).filter((b) => b.textContent.startsWith('D-'))
    expect(cards.map((b) => b.textContent)).toEqual([
      expect.stringMatching(/^D-1Delivery by 15 January\.Changed 1 timeLatest .*2026 · first agreed .*2026$/),
      expect.stringMatching(/^D-2We keep the weekly meeting\.StandsAgreed .*2026$/),
    ])
    expect(screen.queryByText('Delivery by 20 December.')).not.toBeInTheDocument()

    const [top] = cards
    if (!top) return
    await user.click(top)
    const history = screen.getByRole('list', { name: 'History of D-1' })
    expect(within(history).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      expect.stringMatching(/2026ChangedlatestDelivery by 15 January\.Customer sync$/),
      expect.stringMatching(/2026AgreedDelivery by 20 December\. \(Kari\)Customer sync$/),
    ])

    await user.click(within(history).getByRole('button', { name: /^Agreed: change D-1/ }))
    expect(screen.getByRole('menuitemradio', { name: 'Dropped' })).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByRole('menuitem', { name: 'Remove from the log' })).toHaveAttribute('aria-disabled', 'true')
    await user.keyboard('{Escape}')
    await user.click(within(history).getByRole('button', { name: /^Changed: change D-1/ }))
    await user.click(screen.getByRole('menuitemradio', { name: 'Dropped' }))
    await waitFor(() => expect(db.decisions.find((d) => d.id === 901)?.status).toBe('dropped'))
    expect(await screen.findByText('2 decisions · 0 changed · 1 dropped · 2 meetings')).toBeInTheDocument()

    await user.click(within(history).getByRole('button', { name: /^Dropped: change D-1/ }))
    await user.click(screen.getByRole('menuitem', { name: 'Remove from the log' }))
    await waitFor(() => expect(db.decisions.find((d) => d.id === 901)?.versions).toHaveLength(1))
    expect(await screen.findByText('2 decisions · 0 changed · 0 dropped · 1 meeting')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Delete D-2' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete D-2?' })
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(db.decisions.some((d) => d.id === 904)).toBe(false))
    expect(await screen.findByText('1 decision · 0 changed · 0 dropped · 1 meeting')).toBeInTheDocument()
  })

  it('keeps the place of the keyboard, and reads a decision before its buttons', async () => {
    const { user } = renderApp('#/decisions/900', withLog)
    const card = async (number: number) => screen.findByRole('button', { name: new RegExp(`^D-${String(number)}`) })
    const edit = () => screen.getByRole('button', { name: 'Edit D-1' })
    expect((await card(1)).compareDocumentPosition(edit())).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    const said = () => screen.getAllByRole('status').map((s) => s.textContent).join('')

    edit().focus()
    await user.keyboard('{Enter}')
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(edit()).toHaveFocus()
    await user.keyboard('{Enter}')
    await user.type(screen.getByRole('textbox', { name: 'Decision' }), ' At noon.')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(edit()).toHaveFocus())
    expect(said()).toContain('Saved: Delivery by 15 January. At noon.')

    await user.click(screen.getByRole('button', { name: 'Add decision' }))
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.getByRole('button', { name: 'Add decision' })).toHaveFocus()
    await user.keyboard('{Enter}')
    await user.keyboard('Reports are sent as PDF only.')
    await user.click(screen.getByRole('button', { name: 'Add to the log' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Add decision' })).toHaveFocus())
    expect(said()).toContain('Added to the log: Reports are sent as PDF only.')

    await user.click(screen.getByRole('button', { name: 'Delete D-2' }))
    await user.click(within(screen.getByRole('dialog', { name: 'Delete D-2?' })).getByRole('button', { name: 'Delete' }))
    await waitFor(async () => expect(await card(3)).toHaveFocus())
    expect(said()).toContain('Deleted D-2')
  })

  it('shows the decisions as a timeline, newest meeting first', async () => {
    const { user } = renderApp('#/decisions/900', withLog)
    await user.click(await screen.findByRole('button', { name: 'By meeting' }))
    const first = await screen.findByText('Delivery by 15 January.')
    const days = within(first.closest('ol') as HTMLElement).getAllByRole('heading', { level: 2 })
    expect(days).toHaveLength(2)
    expect(days[0]).toHaveTextContent(/2026.*Customer sync/)
    const lines = screen.getAllByRole('listitem').filter((li) => li.textContent.startsWith('D-'))
    expect(lines.map((li) => li.textContent)).toEqual([
      'D-1ChangedDelivery by 15 January.',
      'D-1AgreedDelivery by 20 December. (Kari)Replaced later',
      'D-2AgreedWe keep the weekly meeting.',
    ])

    await user.selectOptions(screen.getByRole('combobox', { name: 'Series' }), 'Board')
    expect(await screen.findByText(/^Nothing in the log yet/)).toBeInTheDocument()
    expect(window.location.hash).toBe('#/decisions/910')
  })

  const openExport = async (user: ReturnType<typeof renderApp>['user']) => {
    await user.click(await screen.findByRole('button', { name: 'Export' }))
    return within(screen.getByRole('dialog', { name: 'Export' }))
  }

  it('exports the log as a Word or Markdown file and says where it went, or why not', async () => {
    const { user, db } = renderApp('#/decisions/900', withLog)
    let dialog = await openExport(user)
    expect(dialog.getByRole('radio', { name: 'Decisions only' })).toBeChecked()
    expect(dialog.getByRole('radio', { name: 'Markdown file' })).toBeChecked()
    await user.click(dialog.getByRole('radio', { name: 'Word file' }))
    await user.click(dialog.getByRole('button', { name: 'Export' }))
    expect(await screen.findByText(/^Saved: .*Decision log.*Customer X decisions\.docx$/)).toBeInTheDocument()
    expect(screen.queryByRole('dialog', { name: 'Export' })).not.toBeInTheDocument()
    dialog = await openExport(user)
    await user.click(dialog.getByRole('radio', { name: 'Markdown file' }))
    await user.click(dialog.getByRole('button', { name: 'Export' }))
    expect(await screen.findByText(/^Saved: .*Customer X decisions\.md$/)).toBeInTheDocument()
    db.exportFailure = { status: 409, detail: 'A file with that name is in the folder.' }
    dialog = await openExport(user)
    await user.click(dialog.getByRole('button', { name: 'Export' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Not exported: A file with that name is in the folder.')
    expect(screen.queryByText(/^Saved: /)).not.toBeInTheDocument()
  })

  it('keeps the last export choices, apart from those for a meeting', async () => {
    localStorage.setItem('meetingnotes.exportTarget', 'print')
    const { user } = renderApp('#/decisions/900', withLog)
    let dialog = await openExport(user)
    expect(dialog.getByRole('radio', { name: 'Markdown file' })).toBeChecked()
    await user.click(dialog.getByRole('radio', { name: 'Decisions and who decided' }))
    await user.click(dialog.getByRole('radio', { name: 'Word file' }))
    await user.click(dialog.getByRole('button', { name: 'Export' }))
    await screen.findByText(/^Saved: /)
    // Another series mounts the export again, so the choices come from storage.
    await user.selectOptions(screen.getByRole('combobox', { name: 'Series' }), 'Board')
    await screen.findByRole('heading', { level: 1, name: 'Board' })
    dialog = await openExport(user)
    expect(dialog.getByRole('radio', { name: 'Decisions and who decided' })).toBeChecked()
    expect(dialog.getByRole('radio', { name: 'Word file' })).toBeChecked()
    expect(localStorage.getItem('meetingnotes.exportTarget')).toBe('print')
  })

  it('closes the export with Cancel or Escape, back on its button', async () => {
    const { user } = renderApp('#/decisions/900', withLog)
    let dialog = await openExport(user)
    await user.click(dialog.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog', { name: 'Export' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Export' })).toHaveFocus()
    dialog = await openExport(user)
    expect(dialog.getByRole('button', { name: 'Export' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog', { name: 'Export' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Export' })).toHaveFocus()
  })

  it('prints the log from its own page', async () => {
    const print = vi.spyOn(window, 'print').mockImplementation(() => undefined)
    const { user } = renderApp('#/decisions/900', withLog)
    const dialog = await openExport(user)
    await user.click(dialog.getByRole('radio', { name: 'Print or PDF' }))
    await user.click(dialog.getByRole('button', { name: 'Export' }))
    await waitFor(() => expect(print).toHaveBeenCalledTimes(1))
    expect(document.querySelector('.print-title')).toHaveTextContent('Customer X: decisions')
    print.mockRestore()
  })

  it('is in the side menu once a series exists', async () => {
    const { user } = renderApp('#/', withLog)
    await user.click(await screen.findByRole('button', { name: 'Decision log' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Board' })).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Series' })).toHaveDisplayValue('Board')
  })
})

describe('the front page', () => {
  const mine = () => screen.findByRole('region', { name: 'Your action items' })
  const tasks = (region: HTMLElement) => within(region).getAllByRole('checkbox').map((box) => box.getAttribute('aria-label')?.replace('Done: ', ''))

  it('says what the latest meeting was about, and when it was while it has no summary', async () => {
    const { db } = renderApp('#/')
    const link = await screen.findByRole('link', { name: /^Latest meeting/ })
    const id = Number(link.getAttribute('href')?.split('/').at(-1))
    expect(db.summaries.some((x) => x.meeting_id === id)).toBe(false)
    await waitFor(() => expect(link).toHaveAccessibleName(/\d{1,2}:\d{2}/))
    stop?.()

    const next = renderApp('#/', (d) => (d.meetings = d.meetings.filter((m) => m.started_at <= (d.meetings.find((x) => x.id === 1)?.started_at ?? ''))))
    expect(await screen.findByText(/^The team went through what is left before the March release\./)).toBeInTheDocument()
    expect(next.db.meetings.length).toBeGreaterThan(1)
  })

  it('lists the open action items that are yours, by date, with a late one marked in words', async () => {
    renderApp('#/')
    const items = await mine()
    expect(tasks(items)).toContain('Write the migration checklist')
    expect(tasks(items)).toContain('Skrive migreringen')
    expect(tasks(items)).not.toContain('Ask the support team which exports customers use most')
    expect(tasks(items)[0]).toBe('Send the pilot plan to the steering group')
    expect(within(items).getAllByText('Overdue')).toHaveLength(1)
    // The word stands apart from the date for those who hear the link's name.
    expect(within(items).getByRole('link', { name: /Overdue (?=\S)/ })).toBeInTheDocument()
    expect(within(items).getByRole('link', { name: /^All \d+ open action items$/ })).toHaveAttribute('href', '#/action-items')
  })

  it('finds yours under the name you gave yourself, and those you share', async () => {
    renderApp('#/', (db) => {
      const me = db.meetings.find((m) => m.id === 1)?.speakers.find((s) => s.is_me)
      if (me) me.display_name = 'Kari'
      for (const item of db.actionItems) if (/^(Ask the support|Update the release)/.test(item.task)) item.owner = item.task.startsWith('Ask') ? 'kari' : 'Ola, Kari'
      // The front page shows five of yours. With this one there would be six, from Monday to Friday before the last one.
      db.actionItems = db.actionItems.filter((item) => item.task !== 'Skrive migreringen')
    })
    const items = await mine()
    expect(tasks(items)).toEqual(expect.arrayContaining(['Ask the support team which exports customers use most', 'Update the release page with the new scope']))
    expect(within(items).getByText(/Ola, Kari/)).toBeInTheDocument()
  })

  it('says so when none are yours', async () => {
    renderApp('#/', (db) => {
      for (const item of db.actionItems) item.owner = 'Ola'
    })
    const items = await mine()
    expect(within(items).getByText(/^None of the \d+ open action items are yours\./)).toBeInTheDocument()
    expect(within(items).queryByRole('checkbox')).not.toBeInTheDocument()
    expect(within(items).getByRole('link', { name: /^All \d+ open action items$/ })).toBeInTheDocument()
  })

  it('lists earlier meetings only while the side menu is away', async () => {
    const { user } = renderApp('#/')
    await mine()
    expect(screen.queryByRole('region', { name: 'Earlier meetings' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Hide the side menu' }))
    const meetings = await screen.findByRole('region', { name: 'Earlier meetings' })
    const links = within(meetings).getAllByRole('link')
    expect(links.length).toBeGreaterThan(0)
    expect(links.length).toBeLessThanOrEqual(4)
  })

  it('has the earlier meetings in a narrow window, where the side menu is behind its button', async () => {
    const media = vi.spyOn(window, 'matchMedia').mockImplementation(
      (query) => ({ matches: query === SIDEBAR_OVERLAY_QUERY, addEventListener: () => undefined, removeEventListener: () => undefined }) as unknown as MediaQueryList,
    )
    try {
      renderApp('#/')
      expect(await screen.findByRole('region', { name: 'Earlier meetings' })).toBeInTheDocument()
    } finally {
      media.mockRestore()
    }
  })

  it('goes on to the link to all of them after the last one of yours', async () => {
    const { user } = renderApp('#/', (db) => {
      db.actionItems.forEach((item, i) => (item.owner = i === 0 ? 'me' : 'Ola'))
    })
    const items = await mine()
    await user.click(within(items).getByRole('checkbox'))
    await waitFor(() => expect(within(items).queryByRole('checkbox')).not.toBeInTheDocument())
    expect(within(items).getByRole('link', { name: /^All \d+ open action items$/ })).toHaveFocus()
  })

  it('ticks an action item off and moves focus to the next one', async () => {
    const { user } = renderApp('#/')
    const items = await mine()
    const boxes = within(items).getAllByRole('checkbox')
    const [first, second] = boxes
    if (!first || !second) throw new Error('needs two open items')
    const next = second.getAttribute('aria-label')
    await user.click(first)
    await waitFor(() => expect(within(items).getAllByRole('checkbox')[0]).toHaveAccessibleName(next ?? ''))
    expect(within(items).getAllByRole('checkbox')[0]).toHaveFocus()
    expect(within(items).getByRole('status')).toHaveTextContent(/^Marked done: /)
  })
})

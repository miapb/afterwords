import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { delay, http, HttpResponse, type RequestHandler } from 'msw'
import { MOCK_CONNECTION } from '../api/connection'
import { resetClient } from '../api/client'
import { dayKey, formatDay } from '../lib/actionItems'
import type { Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'
import { openTab } from './openTab'

let stop: (() => void) | null = null

beforeAll(() => {
  // jsdom has no pointer capture.
  HTMLElement.prototype.setPointerCapture = () => undefined
})

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

type Db = ReturnType<typeof createMockServer>['db']

/** Names the voices of meeting 1. */
const nameSpeakers = (db: Db) => {
  for (const s of db.meetings.find((m) => m.id === 1)?.speakers ?? []) s.display_name = { 'Speaker 1': 'Kari', 'Speaker 2': 'Ola' }[s.label] ?? null
}

function renderApp(hash: string, start: Scenario | ((db: Db) => void) = 'default', ...overrides: RequestHandler[]) {
  const { server, db } = createMockServer(typeof start === 'string' ? start : 'default')
  if (typeof start !== 'string') start(db)
  server.listen({ onUnhandledFrame: 'error' })
  server.use(...overrides)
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

const SAID_FRIDAY = 'Update the release page with the new scope'
/** The item that says "Friday", with the day the service worked out. */
const saidFriday = (day: string) => (db: Db) => {
  for (const i of db.actionItems.filter((i) => i.task === SAID_FRIDAY)) i.due_date = day
}

const url = (path: string) => `${MOCK_CONNECTION.baseUrl}${path}`
const OVERDUE = 'Send the pilot plan to the steering group'
const NO_DATE = 'Ask the support team which exports customers use most'
const DONE = 'Try the list at 1024 pixels wide'

const pageTitle = () => screen.findByRole('heading', { level: 1, name: 'Action items' })
const group = (name: string | RegExp) => {
  const heading = screen.getByRole('heading', { level: 2, name })
  const section = heading.closest('section')
  if (!section) throw new Error('no group section')
  return section
}
const show = (state: string) => within(screen.getByRole('group', { name: 'Show' })).getByRole('button', { name: state })
const box = (task: string) => screen.getByRole('checkbox', { name: task })
const more = (task: string) => screen.getByRole('button', { name: `More: ${task}` })
const pick = async (user: ReturnType<typeof userEvent.setup>, task: string, entry: string) => {
  await user.click(more(task))
  await user.click(screen.getByRole('menuitem', { name: entry }))
}

describe('action items page', () => {
  it('groups open items by due, with a link back to each meeting', async () => {
    const { user } = renderApp('#/action-items')
    await pageTitle()
    await screen.findByRole('checkbox', { name: OVERDUE })
    expect(show('Open')).toHaveAttribute('aria-pressed', 'true')

    const overdue = group(/^Overdue/)
    expect(within(overdue).getByRole('checkbox', { name: OVERDUE })).not.toBeChecked()
    expect(within(overdue).getByLabelText(`Due date for: ${OVERDUE} (overdue)`)).toBeInTheDocument()
    expect(within(group(/^No date/)).getByRole('checkbox', { name: NO_DATE })).toBeInTheDocument()
    expect(within(group(/^Later/)).getByRole('checkbox', { name: 'Send the receipts to the travel office' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: /^Done/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: DONE })).not.toBeInTheDocument()

    const link = within(overdue).getByRole('link', { name: /^Steering group: rollout plan/ })
    expect(link).toHaveAttribute('href', '#/meetings/10')
    await user.click(link)
    await screen.findByRole('region', { name: 'Summary' })
    expect(window.location.hash).toBe('#/meetings/10')
  })

  it('keeps Done collapsed under All, and lists only done items under Done', async () => {
    const { user } = renderApp('#/action-items')
    await pageTitle()
    await screen.findByRole('checkbox', { name: OVERDUE })

    await user.click(show('All'))
    const toggle = within(group(/^Done/)).getByRole('button', { name: /^Done/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('checkbox', { name: DONE })).not.toBeInTheDocument()
    await user.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(box(DONE)).toBeChecked()

    await user.click(show('Done'))
    expect(box(DONE)).toBeChecked()
    expect(screen.queryByRole('checkbox', { name: OVERDUE })).not.toBeInTheDocument()
    expect(within(screen.getByRole('heading', { level: 2, name: /^Done/ })).queryByRole('button')).toBeNull()
  })

  it('ticks at once, keeps the item in place, and unticks it again', async () => {
    const { db, user } = renderApp('#/action-items')
    await pageTitle()
    await user.click(await screen.findByRole('checkbox', { name: OVERDUE }))
    expect(box(OVERDUE)).toBeChecked()
    await waitFor(() => expect(db.actionItems.find((i) => i.task === OVERDUE)?.done).toBe(true))
    // Still in its group under Open, so it can be unticked from the keyboard.
    expect(within(group(/^Overdue/)).getByRole('checkbox', { name: OVERDUE })).toHaveFocus()

    await user.click(box(OVERDUE))
    expect(box(OVERDUE)).not.toBeChecked()
    await waitFor(() => expect(db.actionItems.find((i) => i.task === OVERDUE)?.done).toBe(false))
    expect(db.actionItems.find((i) => i.task === OVERDUE)?.done_at).toBeNull()

    await user.click(box(OVERDUE))
    await waitFor(() => expect(db.actionItems.find((i) => i.task === OVERDUE)?.done).toBe(true))
    // Another filter lets the ticked item go.
    await user.click(show('All'))
    await user.click(show('Open'))
    expect(screen.queryByRole('checkbox', { name: OVERDUE })).not.toBeInTheDocument()
  })

  it('rolls a refused tick back and says so', async () => {
    const { server, user } = renderApp('#/action-items')
    await pageTitle()
    server.use(http.patch(url('/meetings/:id/action-items/:itemId'), () => HttpResponse.json({ detail: 'disk full' }, { status: 503 })))
    await user.click(await screen.findByRole('checkbox', { name: OVERDUE }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/^Not saved/)
    await waitFor(() => expect(box(OVERDUE)).not.toBeChecked())
  })

  it('filters by owner', async () => {
    const { user } = renderApp('#/action-items')
    await pageTitle()
    await screen.findByRole('checkbox', { name: OVERDUE })
    const owner = screen.getByRole('combobox', { name: 'Owner' })

    await user.selectOptions(owner, 'Unnamed speakers')
    expect(box(NO_DATE)).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: OVERDUE })).not.toBeInTheDocument()

    await user.selectOptions(owner, 'No owner')
    expect(box('Send the receipts to the travel office')).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: NO_DATE })).not.toBeInTheDocument()

    await user.selectOptions(owner, 'Everyone')
    expect(box(OVERDUE)).toBeInTheDocument()
  })

  it('offers only the owners with items under Open, Done or All, and keeps the one picked', async () => {
    const { user } = renderApp('#/action-items', nameSpeakers)
    await pageTitle()
    await screen.findByRole('checkbox', { name: OVERDUE })
    const names = () => within(screen.getByRole('combobox', { name: 'Owner' })).getAllByRole('option').map((o) => o.textContent)
    await waitFor(() => expect(names()).toContain('Ola'))

    await user.selectOptions(screen.getByRole('combobox', { name: 'Owner' }), 'Kari')
    await user.click(show('Done'))
    // Kari has nothing done, but stays while picked; Ola has nothing done either.
    expect(names()).toContain('Kari')
    expect(names()).not.toContain('Ola')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Owner' }), 'Everyone')
    expect(names()).not.toContain('Kari')
  })

  it('takes a name with another hyphen for the same person', async () => {
    const { user } = renderApp('#/action-items', (db) => {
      for (const item of db.actionItems) {
        if (item.task === OVERDUE) item.owner = 'Anne\u2011Marie'
        if (item.task === DONE) item.owner = 'Anne-Marie'
      }
    })
    await pageTitle()
    await screen.findByRole('checkbox', { name: OVERDUE })
    const owner = screen.getByRole('combobox', { name: 'Owner' })
    await user.click(show('Done'))
    await user.selectOptions(owner, 'Anne-Marie')
    expect(owner).toHaveValue('Anne-Marie')
    expect(screen.getAllByRole('checkbox')).toEqual([box(DONE)])
    await user.click(show('Open'))
    expect(owner).toHaveValue('Anne\u2011Marie')
    expect(screen.getAllByRole('checkbox')).toEqual([box(OVERDUE)])
  })

  it('filters by meeting, together with the owner', async () => {
    const { db, user } = renderApp('#/action-items', nameSpeakers)
    await pageTitle()
    await screen.findByRole('checkbox', { name: OVERDUE })
    const owner = screen.getByRole('combobox', { name: 'Owner' })
    const meeting = screen.getByRole('combobox', { name: 'Meeting' })
    const options = (menu: HTMLElement) => within(menu).getAllByRole('option').map((o) => o.textContent)

    // Newest first, under their months.
    const months = within(meeting).getAllByRole('group')
    expect(months.length).toBeGreaterThan(0)
    expect(months.flatMap((m) => options(m))).toEqual(options(meeting).slice(1))

    await user.selectOptions(meeting, '1')
    expect(box(NO_DATE)).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: OVERDUE })).not.toBeInTheDocument()
    // Only the people of that meeting are left to choose from, and the other way round.
    expect(options(owner)).toEqual(['Everyone', 'Kari', 'me', 'Ola'])
    await user.selectOptions(owner, 'Kari')
    expect(screen.getAllByRole('checkbox')).toHaveLength(1)
    const title = db.meetings.find((m) => m.id === 1)?.title ?? ''
    expect(options(meeting)).toEqual(['All meetings', expect.stringContaining(`${title}, `)])

    await user.click(show('Done'))
    expect(screen.getByText('Nothing done for Kari from this meeting yet.')).toBeInTheDocument()
    expect(meeting).toHaveValue('1')
    expect(options(meeting)).toEqual(['All meetings', expect.stringContaining(`${title}, `)])
    await user.click(show('Open'))
    await user.selectOptions(owner, 'Everyone')
    await user.selectOptions(meeting, 'All meetings')
    expect(box(OVERDUE)).toBeInTheDocument()
  })

  it('offers an item the people of its own meeting, and others by typing', async () => {
    const { db, user } = renderApp('#/action-items', nameSpeakers)
    await pageTitle()
    const field = await screen.findByRole('combobox', { name: `Person for: ${OVERDUE}` })
    await waitFor(() => expect(within(screen.getByRole('combobox', { name: 'Owner' })).getByRole('option', { name: 'Kari' })).toBeInTheDocument())
    await user.click(field)
    expect(screen.queryByRole('option', { name: /^Kari/ })?.closest('[role=listbox]') ?? null).toBeNull()
    expect(field).toHaveAccessibleDescription('Type to find others')

    await user.clear(field)
    await user.type(field, 'kar')
    const title = db.meetings.find((m) => m.id === 1)?.title ?? ''
    const found = within(screen.getByRole('listbox', { name: 'People' })).getByRole('option')
    expect(found).toHaveTextContent(`Kari ${title}, `)
    await user.click(found)
    await waitFor(() => expect(db.actionItems.find((i) => i.task === OVERDUE)?.owner).toBe('Kari'))
    // The field can be too narrow for all of several names.
    await waitFor(() => expect(field).toHaveAttribute('title', 'Kari'))
  })

  it('renames an owner on all their items, and takes another one off', async () => {
    const { user } = renderApp('#/action-items', nameSpeakers)
    await pageTitle()
    await screen.findByRole('checkbox', { name: OVERDUE })
    const owner = () => screen.getByRole('combobox', { name: 'Owner' })
    const names = () => within(owner()).getAllByRole('option').map((o) => o.textContent)
    await waitFor(() => expect(names()).toContain('Kari'))
    expect(screen.queryByRole('button', { name: /Rename or remove/ })).not.toBeInTheDocument()
    // Unnamed speakers are different people in each meeting, so there is no one to rename.
    await user.selectOptions(owner(), 'Unnamed speakers')
    expect(screen.queryByRole('button', { name: /Rename or remove/ })).not.toBeInTheDocument()

    await user.selectOptions(owner(), 'Kari')
    await user.click(screen.getByRole('button', { name: 'Rename or remove Kari' }))
    const dialog = await screen.findByRole('dialog')
    const field = within(dialog).getByRole('combobox', { name: 'New name' })
    await user.clear(field)
    await user.type(field, 'Nora')
    await user.click(within(dialog).getByRole('button', { name: 'Rename' }))
    await waitFor(() => expect(owner()).toHaveValue('Nora'))
    expect(box(NO_DATE)).toBeInTheDocument()
    expect(names()).not.toContain('Kari')

    await user.selectOptions(owner(), 'Ola')
    await user.click(screen.getByRole('button', { name: 'Rename or remove Ola' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Remove from all' }))
    await waitFor(() => expect(owner()).toHaveValue('*'))
    expect(names()).not.toContain('Ola')
  })

  it('edits the task in its own column, and keeps the other columns as they are', async () => {
    const { db, user } = renderApp('#/action-items')
    await pageTitle()
    await screen.findByRole('checkbox', { name: OVERDUE })
    await pick(user, OVERDUE, 'Edit')
    expect(screen.queryByRole('form')).not.toBeInTheDocument()
    const task = screen.getByRole('textbox', { name: 'Task' })
    expect(task).toHaveFocus()
    await user.clear(task)
    await user.type(task, 'Send the revised pilot plan{Enter}')

    const edited = await screen.findByRole('checkbox', { name: 'Send the revised pilot plan' })
    expect(edited).toBeInTheDocument()
    const saved = db.actionItems.find((i) => i.task === 'Send the revised pilot plan')
    expect(saved?.edited).toBe(true)
    await waitFor(() => expect(more('Send the revised pilot plan')).toHaveFocus())

    // Escape leaves the row as it was.
    await pick(user, 'Send the revised pilot plan', 'Edit')
    await user.type(screen.getByRole('textbox', { name: 'Task' }), ' now')
    await user.keyboard('{Escape}')
    expect(box('Send the revised pilot plan')).toBeInTheDocument()
  })

  it('keeps focus on an item whose new day moved it to another group', async () => {
    renderApp('#/action-items')
    await pageTitle()
    await screen.findByRole('checkbox', { name: OVERDUE })
    fireEvent.change(screen.getByLabelText(new RegExp(`^Due date for: ${OVERDUE}`)), { target: { value: '' } })
    await waitFor(() => expect(within(group(/^No date/)).getByRole('button', { name: `More: ${OVERDUE}` })).toHaveFocus())
    expect(screen.queryByRole('heading', { name: /^Overdue/ })).not.toBeInTheDocument()
  })

  it('changes the person and the day on the row, and keeps what was said until a day is chosen', async () => {
    const said = SAID_FRIDAY
    const today = new Date()
    const { db, user } = renderApp('#/action-items', saidFriday(dayKey(today)))
    await pageTitle()
    await screen.findByRole('checkbox', { name: NO_DATE })
    // "Friday" was said: the item is listed by that day, but no day is set and the words show in its place.
    expect(within(group(/^This week/)).getByRole('checkbox', { name: said })).toBeInTheDocument()
    const meaning = `Said in the meeting: Friday. Taken to mean ${formatDay(dayKey(today), today)}`
    const day = screen.getByLabelText(`Due date for: ${said}. ${meaning}`)
    expect(day).toHaveValue('')
    expect(day.previousSibling).toHaveTextContent(/^Friday$/)
    expect(day.parentElement).toHaveAttribute('title', meaning)

    const person = screen.getByRole('combobox', { name: `Person for: ${said}` })
    expect(person).toHaveValue('Speaker 2')
    await user.clear(person)
    await user.type(person, 'me{Enter}')
    await waitFor(() => expect(db.actionItems.find((i) => i.task === said)?.owner).toBe('me'))

    fireEvent.change(day, { target: { value: '2031-01-15' } })
    await waitFor(() => expect(within(group(/^Later/)).getByRole('checkbox', { name: said })).toBeInTheDocument())
    expect(db.actionItems.find((i) => i.task === said)?.due_date).toBe('2031-01-15')
    await waitFor(() => expect(more(said)).toHaveFocus())
  })

  it('never calls an item late for a day that was only worked out', async () => {
    renderApp('#/action-items', saidFriday('2026-01-02'))
    await pageTitle()
    const said = SAID_FRIDAY
    await screen.findByRole('checkbox', { name: said })
    expect(within(group(/^No date/)).getByRole('checkbox', { name: said })).toBeInTheDocument()
    expect(within(group(/^Overdue/)).getAllByRole('checkbox')).toHaveLength(1)
    expect(screen.getByLabelText(new RegExp(`^Due date for: ${said}`)).getAttribute('aria-label')).not.toContain('overdue')
  })

  it('lists such an item on the start page by its day, with the words', async () => {
    const today = new Date()
    renderApp('#/', (db) => {
      saidFriday(dayKey(today))(db)
      for (const i of db.actionItems.filter((i) => i.task === SAID_FRIDAY)) i.owner = 'me'
    })
    const items = await screen.findByRole('region', { name: 'Your action items' })
    const boxes = await within(items).findAllByRole('checkbox')
    // After the one that is overdue, before those without a day.
    expect(boxes.map((b) => b.getAttribute('aria-label')).slice(0, 2)).toEqual([`Done: ${OVERDUE}`, `Done: ${SAID_FRIDAY}`])
    const words = within(items).getByText('Friday')
    expect(words).toHaveAttribute('title', `Said in the meeting: Friday. Taken to mean ${formatDay(dayKey(today), today)}`)
  })

  it('keeps keys on the hidden date field from changing the day', async () => {
    const { db } = renderApp('#/action-items')
    await pageTitle()
    await screen.findByRole('checkbox', { name: OVERDUE })
    const before = db.actionItems.find((i) => i.task === OVERDUE)?.due_date
    const day = screen.getByLabelText(`Due date for: ${OVERDUE} (overdue)`)
    day.focus()
    expect(fireEvent.keyDown(day, { key: 'ArrowUp' })).toBe(false)
    expect(fireEvent.keyDown(day, { key: 'Backspace' })).toBe(false)
    expect(fireEvent.keyDown(day, { key: 'Tab' })).toBe(true)
    expect(day).toHaveValue(before)
    expect(db.actionItems.find((i) => i.task === OVERDUE)?.due_date).toBe(before)
  })

  it('deletes an item after confirming', async () => {
    const { db, user } = renderApp('#/action-items')
    await pageTitle()
    await screen.findByRole('checkbox', { name: OVERDUE })
    await pick(user, OVERDUE, 'Delete')
    const confirm = screen.getByRole('dialog', { name: 'Delete this action item?' })
    await user.click(within(confirm).getByRole('button', { name: 'Cancel' }))
    expect(box(OVERDUE)).toBeInTheDocument()

    await pick(user, OVERDUE, 'Delete')
    await user.click(within(screen.getByRole('dialog', { name: 'Delete this action item?' })).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(screen.queryByRole('checkbox', { name: OVERDUE })).not.toBeInTheDocument())
    expect(db.actionItems.some((i) => i.task === OVERDUE)).toBe(false)
    expect(screen.getByText('Action item deleted.')).toHaveAttribute('role', 'status')
    // Its group went with it, so focus lands on the page title.
    await waitFor(() => expect(screen.getByRole('heading', { level: 1, name: 'Action items' })).toHaveFocus())
  })

  it('fills in when the service takes items from older summaries after the start', async () => {
    const { db } = renderApp('#/action-items')
    await pageTitle()
    await screen.findByRole('checkbox', { name: OVERDUE })
    const taken = db.actionItems.find((i) => i.task === NO_DATE)
    if (!taken) throw new Error('no item')
    db.actionItems.push({ ...taken, id: 99, task: 'Taken after the start' })
    db.revision += 1
    expect(await screen.findByRole('checkbox', { name: 'Taken after the start' })).toBeInTheDocument()
  })

  it("gives a meeting's owners room for their names, until the person chooses a width", async () => {
    const names = 'Aleksander Haugland, Bjørn-Åge Kvamme'
    const { user } = renderApp('#/meetings/1', (db) => {
      const item = db.actionItems.find((i) => i.meeting_id === 1)
      if (item) item.owner = names
    })
    await openTab(user, 'Action items')
    expect(await screen.findByDisplayValue(names)).toHaveAttribute('title', names)
    const handle = screen.getByRole('separator', { name: 'Width of the Owner column' })
    const width = () => Number(handle.getAttribute('aria-valuenow'))
    expect(width()).toBeGreaterThan(272)
    handle.focus()
    await user.keyboard('{Home}')
    expect(width()).toBe(80)
    // Back to the usual width, which fits the names again.
    await user.keyboard('{Enter}')
    expect(width()).toBeGreaterThan(272)
  })

  it('widens a column from the keyboard and keeps the width', async () => {
    const { user } = renderApp('#/action-items')
    const handle = await screen.findByRole('separator', { name: 'Width of the Owner column' })
    expect(handle).toHaveAttribute('aria-valuenow', '116')

    handle.focus()
    await user.keyboard('{ArrowLeft}')
    expect(handle).toHaveAttribute('aria-valuenow', '132')
    expect(window.localStorage.getItem('meetingnotes.actionItemColumns')).toContain('"owner":132')

    await user.dblClick(handle)
    expect(handle).toHaveAttribute('aria-valuenow', '116')
  })

  it('says plainly when there is nothing', async () => {
    renderApp('#/action-items', 'empty')
    await pageTitle()
    expect(await screen.findByText(/^No action items yet\./)).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: 'Owner' })).not.toBeInTheDocument()
  })
})

describe('resetting the filters', () => {
  it('offers a reset only while a filter is used, and shows everything open again', async () => {
    const { user } = renderApp('#/action-items')
    await pageTitle()
    await waitFor(() => box(OVERDUE))
    const reset = () => screen.queryByRole('button', { name: 'Reset filters' })
    expect(reset()).not.toBeInTheDocument()

    await user.selectOptions(screen.getByRole('combobox', { name: 'Owner' }), 'No owner')
    expect(reset()).toBeInTheDocument()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Owner' }), 'Everyone')
    expect(reset()).not.toBeInTheDocument()

    const meeting = screen.getByRole<HTMLSelectElement>('combobox', { name: 'Meeting' })
    await user.selectOptions(meeting, meeting.options.item(1) ?? '')
    await user.click(screen.getByRole('button', { name: 'All' }))
    await user.click(screen.getByRole('button', { name: 'Reset filters' }))
    expect(screen.getByRole('button', { name: 'Open' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('combobox', { name: 'Meeting' })).toHaveDisplayValue('All meetings')
    expect(box(OVERDUE)).toBeInTheDocument()
    expect(reset()).not.toBeInTheDocument()
    expect(await pageTitle()).toHaveFocus()
  })
})

describe('action items in the sidebar', () => {
  it('shows the open count and opens the page', async () => {
    const { db, user } = renderApp('#/meetings/1')
    const entry = await screen.findByRole('button', { name: /^Action items/ })
    const open = db.actionItems.filter((i) => !i.done).length
    await waitFor(() => expect(entry).toHaveTextContent(`${open} open`))
    expect(entry).not.toHaveAttribute('aria-current')
    await user.click(entry)
    await pageTitle()
    expect(window.location.hash).toBe('#/action-items')
    expect(entry).toHaveAttribute('aria-current', 'page')
  })
})

describe('action items on a meeting', () => {
  const block = () => screen.findByRole('region', { name: 'Action items' })

  it('lists the items in summary order and hides the summary section they came from', async () => {
    renderApp('#/meetings/1')
    await openTab(null, /^Action items/)
    const items = await block()
    await within(items).findByRole('checkbox', { name: 'Write the migration checklist' })
    expect(within(items).getAllByRole('checkbox')).toHaveLength(3)
    expect(within(items).getAllByRole('checkbox')[1]).toHaveAccessibleName(NO_DATE)
    expect(within(items).queryByRole('link', { name: /Weekly sync/ })).not.toBeInTheDocument()
    expect(within(items).queryByRole('link', { name: 'All action items' })).not.toBeInTheDocument()

    await openTab(null, 'Summary')
    const summary = screen.getByRole('region', { name: 'Summary' })
    expect(within(summary).getByRole('heading', { name: 'Decisions' })).toBeInTheDocument()
    expect(within(summary).queryByRole('heading', { name: 'Action items' })).not.toBeInTheDocument()
    expect(within(summary).queryByText(/Write the migration checklist/)).not.toBeInTheDocument()
  })

  it('keeps the summary whole while the items are loading or could not be loaded', async () => {
    renderApp('#/meetings/1', 'default', http.get(url('/action-items'), () => delay('infinite')))
    const summary = await screen.findByRole('region', { name: 'Summary' })
    expect(within(summary).getByRole('heading', { name: 'Action items' })).toBeInTheDocument()
    stop?.()
    stop = null

    renderApp('#/meetings/1', 'default', http.get(url('/action-items'), () => HttpResponse.json({ detail: 'disk full' }, { status: 503 })))
    await openTab(null, /^Action items/)
    const items = await block()
    expect(await within(items).findByText('Action items could not be loaded')).toBeInTheDocument()
    await openTab(null, 'Summary')
    const failed = screen.getByRole('region', { name: 'Summary' })
    expect(within(failed).getByRole('heading', { name: 'Action items' })).toBeInTheDocument()
    expect(within(failed).getByText(/Write the migration checklist/)).toBeInTheDocument()
  })

  it('keeps the summary whole when a search hit is in its action items', async () => {
    renderApp('#/meetings/1?q=release+page')
    await openTab(null, /^Action items/)
    const items = await block()
    await within(items).findByRole('checkbox', { name: 'Write the migration checklist' })
    await openTab(null, 'Summary')
    const summary = screen.getByRole('region', { name: 'Summary' })
    expect(within(summary).getByRole('heading', { name: 'Action items' })).toBeInTheDocument()
    expect(summary).toHaveTextContent('Update the release page with the new scope')
    expect(within(summary).getAllByText('page', { selector: 'mark' }).length).toBeGreaterThan(0)
  })

  it('keeps the summary whole when its section is more than a list', async () => {
    renderApp('#/meetings/4')
    await openTab(null, /^Action items/)
    await block()
    await openTab(null, 'Summary')
    const summary = screen.getByRole('region', { name: 'Summary' })
    expect(within(summary).getByRole('heading', { name: 'Action items' })).toBeInTheDocument()
  })

  it('adds an item by hand and ticks it', async () => {
    const { db, user } = renderApp('#/meetings/1')
    await openTab(user, /^Action items/)
    const items = await block()
    await within(items).findByRole('checkbox', { name: 'Write the migration checklist' })
    await user.click(within(items).getByRole('button', { name: 'Add action item' }))
    const form = within(items).getByRole('form', { name: 'Add an action item' })

    await user.click(within(form).getByRole('button', { name: 'Add' }))
    expect(within(form).getByRole('alert')).toHaveTextContent('Write the task.')

    await user.type(within(form).getByRole('textbox', { name: 'Task' }), 'Share the checklist with the team')
    fireEvent.change(within(form).getByLabelText('Due date'), { target: { value: '2026-12-24' } })
    await user.click(within(form).getByRole('button', { name: 'Add' }))

    const added = await within(items).findByRole('checkbox', { name: 'Share the checklist with the team' })
    expect(within(items).getAllByRole('checkbox').at(-1)).toBe(added)
    expect(added.closest('li')).toHaveTextContent('Added by hand')
    const saved = db.actionItems.find((i) => i.task === 'Share the checklist with the team')
    expect(saved).toMatchObject({ meeting_id: 1, source: 'manual', owner: null, due_date: '2026-12-24' })
    await waitFor(() => expect(within(items).getByRole('button', { name: 'Add action item' })).toHaveFocus())

    await user.click(added)
    await waitFor(() => expect(db.actionItems.find((i) => i.id === saved?.id)?.done).toBe(true))
  })

  it('tells a meeting without items how to add one', async () => {
    renderApp('#/meetings/3')
    await openTab(null, /^Action items/)
    const items = await block()
    expect(await within(items).findByText(/names no action items|show here/)).toBeInTheDocument()
    expect(within(items).queryByRole('checkbox')).not.toBeInTheDocument()
  })
})

describe('deleting several action items', () => {
  it('says that items which no summary has are gone for good', async () => {
    const { user, db } = renderApp('#/action-items', (db) => {
      for (const item of db.actionItems) item.in_summary = false
    })
    await pageTitle()
    await waitFor(() => box(OVERDUE))
    expect(db.actionItems.some((i) => i.in_summary)).toBe(false)
    await user.click(more(OVERDUE))
    await user.click(screen.getByRole('menuitem', { name: 'Select' }))
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    expect(screen.getByRole('dialog')).toHaveTextContent('They cannot be brought back.')
  })

  it('deletes the selected items after asking, and leaves the rest', async () => {
    const { user, db } = renderApp('#/action-items')
    await pageTitle()
    await waitFor(() => box(OVERDUE))
    const before = db.actionItems.length
    expect(screen.queryByRole('button', { name: 'Select several' })).not.toBeInTheDocument()
    await user.click(more(OVERDUE))
    await user.click(screen.getByRole('menuitem', { name: 'Select' }))
    const bar = screen.getByRole('group', { name: 'Selected action items' })
    expect(box(`Select: ${OVERDUE}`)).toBeChecked()
    await waitFor(() => expect(box(`Select: ${OVERDUE}`)).toHaveFocus())
    await user.click(box(`Select: ${OVERDUE}`))
    expect(within(bar).getByRole('button', { name: 'Delete' })).toBeDisabled()
    await user.click(box(`Select: ${OVERDUE}`))
    await user.click(box(`Select: ${NO_DATE}`))
    expect(within(bar).getByRole('status')).toHaveTextContent('2 selected')
    await user.click(within(bar).getByRole('button', { name: 'Delete' }))
    const question = screen.getByRole('dialog', { name: 'Delete 2 action items?' })
    expect(question).toHaveTextContent('A new summary can bring some of them back.')
    await user.click(within(question).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(db.actionItems).toHaveLength(before - 2))
    expect(db.actionItems.some((i) => i.task === OVERDUE || i.task === NO_DATE)).toBe(false)
    await waitFor(() => expect(screen.queryByRole('group', { name: 'Selected action items' })).not.toBeInTheDocument())
    expect(screen.queryByRole('checkbox', { name: OVERDUE })).not.toBeInTheDocument()
  })

  it('selects everything shown, and Cancel deletes nothing', async () => {
    const { user, db } = renderApp('#/action-items')
    await pageTitle()
    await waitFor(() => box(OVERDUE))
    const before = db.actionItems.length
    await user.click(more(OVERDUE))
    await user.click(screen.getByRole('menuitem', { name: 'Select' }))
    const bar = screen.getByRole('group', { name: 'Selected action items' })
    await user.click(within(bar).getByRole('button', { name: 'Select all' }))
    expect(screen.getAllByRole('checkbox').every((c) => (c as HTMLInputElement).checked)).toBe(true)
    await user.click(within(bar).getByRole('button', { name: 'Cancel' }))
    expect(db.actionItems).toHaveLength(before)
    expect(more(OVERDUE)).toBeInTheDocument()
  })
})

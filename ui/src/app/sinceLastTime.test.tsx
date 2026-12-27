import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { MOCK_CONNECTION } from '../api/connection'
import type { MockDb } from '../mocks/data'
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

function renderApp(hash: string, change: (db: MockDb) => void = () => undefined) {
  const { server, db } = createMockServer('standup')
  change(db)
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
  return { db, server, client, user: userEvent.setup() }
}

/** Meeting 1 in a series with one earlier meeting that left an open item. */
const inSeries = (db: MockDb) => {
  const now = db.meetings.find((m) => m.id === 1)
  const before = db.meetings.find((m) => m.id !== 1 && m.started_at < (now?.started_at ?? '') && db.actionItems.some((i) => i.meeting_id === m.id && !i.done))
  if (!before) throw new Error('no earlier meeting with an open item')
  for (const m of db.meetings) m.series_id = m.id === 1 || m.id === before.id ? 90 : null
  return before
}

describe('since last time', () => {
  it('is folded under a summary, and ticks what an earlier meeting left', async () => {
    let task = ''
    const { db, user } = renderApp('#/meetings/1', (d) => {
      const before = inSeries(d)
      task = d.actionItems.find((i) => i.meeting_id === before.id && !i.done)?.task ?? ''
    })
    const toggle = await screen.findByRole('button', { name: /^Since last time/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    await user.click(toggle)
    const list = within(screen.getByRole('list', { name: 'Open action items from earlier meetings' }))
    const box = list.getByRole('checkbox', { name: `Done: ${task}` })
    await user.click(box)
    await waitFor(() => expect(db.actionItems.find((i) => i.task === task)?.done).toBe(true))
    // It stays, so it can be unticked.
    expect(list.getByRole('checkbox', { name: `Done: ${task}` })).toBeChecked()
    await user.click(list.getByRole('checkbox', { name: `Done: ${task}` }))
    await waitFor(() => expect(db.actionItems.find((i) => i.task === task)?.done).toBe(false))
  })

  it('says in words that an item is overdue', async () => {
    renderApp('#/meetings/1', (d) => {
      const before = inSeries(d)
      d.summaries = d.summaries.filter((s) => s.meeting_id !== 1)
      const open = d.actionItems.find((i) => i.meeting_id === before.id && !i.done)
      if (!open) throw new Error('no open item')
      d.actionItems.push({ ...open, id: 700, task: 'Late', due_date: '2020-01-02', due_approximate: false }, { ...open, id: 701, task: 'In time', due_date: '2099-01-02', due_approximate: false })
    })
    const row = async (task: string) => (await screen.findByRole('checkbox', { name: `Done: ${task}` })).closest('li')
    expect(await row('Late')).toHaveTextContent(/Overdue, was due .*2020/)
    expect(await row('In time')).toHaveTextContent(/Due .*2099/)
    expect(await row('In time')).not.toHaveTextContent('Overdue')
  })

  it('is open before there is a summary', async () => {
    renderApp('#/meetings/1', (d) => {
      inSeries(d)
      d.summaries = d.summaries.filter((s) => s.meeting_id !== 1)
    })
    expect(await screen.findByRole('button', { name: /^Since last time/ })).toHaveAttribute('aria-expanded', 'true')
  })

  it('links to the decisions an earlier meeting left', async () => {
    renderApp('#/meetings/3', (d) => {
      // The other way round: meeting 1 has decisions nobody has answered.
      const now = d.meetings.find((m) => m.id === 1)
      if (!now) throw new Error('no meeting 1')
      const before = d.meetings.find((m) => m.id === 3)
      if (!before) throw new Error('no meeting 3')
      ;[now.started_at, before.started_at] = [before.started_at, now.started_at]
    })
    const link = await screen.findByRole('link', { name: /^Go through 2 decisions from/, hidden: true })
    expect(link).toHaveAttribute('href', '#/meetings/1?tab=decisions')
  })

  it('shows the first few and the rest on demand', async () => {
    const { user } = renderApp('#/meetings/1', (d) => {
      const before = inSeries(d)
      const open = d.actionItems.find((i) => i.meeting_id === before.id && !i.done)
      if (!open) throw new Error('no open item')
      for (let n = 0; n < 6; n++) d.actionItems.push({ ...open, id: 700 + n, task: `Extra ${String(n)}` })
    })
    await user.click(await screen.findByRole('button', { name: /^Since last time/ }))
    const list = within(screen.getByRole('list', { name: 'Open action items from earlier meetings' }))
    expect(list.getAllByRole('checkbox')).toHaveLength(5)
    await user.click(screen.getByRole('button', { name: 'Show all' }))
    expect(list.getAllByRole('checkbox').length).toBeGreaterThan(5)
    expect(screen.getByRole('button', { name: 'Show fewer' })).toHaveFocus()
  })

  it('shows what the latest meeting left first, and keeps a ticked item in its place', async () => {
    const { db, user } = renderApp('#/meetings/1', (d) => {
      const [now, last, older] = [1, 2, 3].map((id) => d.meetings.find((m) => m.id === id))
      const some = d.actionItems[0]
      if (!now || !last || !older || !some) throw new Error('no meetings 1 to 3 or no action item')
      for (const m of d.meetings) m.series_id = [1, 2, 3].includes(m.id) ? 90 : null
      now.started_at = '2026-11-20T09:00:00Z'
      last.started_at = '2026-11-13T09:00:00Z'
      older.started_at = '2026-03-06T09:00:00Z'
      const item = (id: number, meeting_id: number, task: string, due_date: string | null) => ({
        ...some,
        id,
        meeting_id,
        task,
        due_date,
        due_approximate: false,
        position: id,
        done: false,
        done_at: null,
      })
      d.actionItems = [
        ...[1, 2, 3, 4, 5].map((n) => item(700 + n, 3, `Old ${String(n)}`, `2020-01-0${String(n)}`)),
        item(710, 2, 'Last week, late', '2020-02-01'),
        item(711, 2, 'Last week, no date', null),
      ]
    })
    await user.click(await screen.findByRole('button', { name: /^Since last time/ }))
    const list = within(screen.getByRole('list', { name: 'Open action items from earlier meetings' }))
    const names = () => list.getAllByRole('checkbox').map((box) => box.getAttribute('aria-label'))
    const expected = ['Last week, late', 'Last week, no date', 'Old 1', 'Old 2', 'Old 3'].map((task) => `Done: ${task}`)
    expect(names()).toEqual(expected)
    await user.click(list.getByRole('checkbox', { name: 'Done: Last week, late' }))
    await waitFor(() => expect(db.actionItems.find((i) => i.id === 710)?.done).toBe(true))
    expect(names()).toEqual(expected)
  })

  it('shows three meetings with decisions and the rest on demand', async () => {
    const { server, user } = renderApp('#/meetings/1', inSeries)
    const earlier = [21, 22, 23, 24].map((id) => ({ meeting_id: id, title: 'Earlier', started_at: '2026-11-20T09:00:00Z', to_decide: 1 }))
    server.use(http.get(`${MOCK_CONNECTION.baseUrl}/meetings/1/earlier`, () => HttpResponse.json(earlier)))
    await user.click(await screen.findByRole('button', { name: /^Since last time4 decisions/ }))
    const list = within(screen.getByRole('list', { name: 'Decisions to go through in earlier meetings' }))
    expect(list.getAllByRole('link')).toHaveLength(3)
    await user.click(screen.getByRole('button', { name: 'Show all' }))
    expect(list.getAllByRole('link')).toHaveLength(4)
  })

  it('says when it could not be loaded, and tries again', async () => {
    const { server, user } = renderApp('#/meetings/1', inSeries)
    let failing = true
    server.use(
      http.get(`${MOCK_CONNECTION.baseUrl}/meetings/1/earlier`, () =>
        failing ? HttpResponse.json({ detail: 'broken' }, { status: 500 }) : undefined,
      ),
    )
    const alert = await screen.findByText(/^What is left since last time could not be loaded/)
    failing = false
    await user.click(within(alert).getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('button', { name: /^Since last time/ })).toBeInTheDocument()
  })

  it.each<[string, string, (db: MockDb) => void]>([
    ['for the first meeting of a series', '#/meetings/3', () => undefined],
    ['without a series', '#/meetings/1', (d) => d.meetings.forEach((m) => (m.series_id = null))],
    [
      'when nothing is left',
      '#/meetings/1',
      (d) => {
        const before = inSeries(d)
        for (const i of d.actionItems) if (i.meeting_id === before.id) i.done = true
        d.summaries = d.summaries.filter((s) => s.meeting_id !== before.id)
      },
    ],
  ])('does not show %s', async (_, hash, change) => {
    const { client } = renderApp(hash, change)
    await screen.findByRole('button', { name: /^Series:/ })
    // Every answer is in, so what is not there now does not come.
    await waitFor(() => expect(client.isFetching()).toBe(0))
    expect(screen.queryByText('Since last time')).not.toBeInTheDocument()
  })
})

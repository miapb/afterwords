import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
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
  return { user: userEvent.setup() }
}

/** The meeting was held on 3 March the year before this one. */
const YEAR = new Date().getFullYear() - 1
const lastYear = (meeting: MockDb['meetings'][number]) => (meeting.started_at = new Date(YEAR, 2, 3, 10).toISOString())

describe('a meeting from another year', () => {
  it('has its year in the Date column of the action items', async () => {
    renderApp('#/action-items', (db) => {
      const item = db.actionItems.find((i) => !i.done)
      const meeting = db.meetings.find((m) => m.id === item?.meeting_id)
      if (meeting) lastYear(meeting)
    })
    expect((await screen.findAllByText(`Mar 3, ${String(YEAR)}`)).length).toBeGreaterThan(0)
  })

  it('has its year in "Since last time", for action items and for decisions', async () => {
    const { user } = renderApp('#/meetings/1', (db) => {
      // One that left both an open item and decisions.
      const before = db.meetings.find((m) => m.id !== 1 && db.actionItems.some((i) => i.meeting_id === m.id && !i.done) && /## (Decisions|Beslutninger)/.test(db.summaries.findLast((s) => s.meeting_id === m.id)?.body_markdown ?? ''))
      if (!before) throw new Error('no such meeting')
      lastYear(before)
      for (const m of db.meetings) m.series_id = m.id === 1 || m.id === before.id ? 90 : null
    })
    await user.click(await screen.findByRole('button', { name: /^Since last time/ }))
    const day = `[A-Z][a-z]{2}, Mar 3, ${String(YEAR)}`
    expect(screen.getAllByText(new RegExp(`^From ${day}`)).length).toBeGreaterThan(0)
    expect(screen.getByRole('link', { name: new RegExp(`^Go through .* from ${day}`) })).toBeInTheDocument()
  })

  it('has its year on the front page', async () => {
    const { user } = renderApp('#/', (db) => {
      db.meetings.forEach(lastYear)
      // The latest one shows its date while it has no summary.
      db.summaries = []
    })
    expect(await screen.findByText(new RegExp(`March 3, ${String(YEAR)}, `))).toBeInTheDocument()
    // The earlier meetings are there while the side menu is away.
    await user.click(await screen.findByRole('button', { name: 'Hide the side menu' }))
    expect((await screen.findAllByText(new RegExp(`^${String(YEAR)} · `))).length).toBeGreaterThan(0)
  })
})

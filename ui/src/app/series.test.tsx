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

function renderApp(hash: string, scenario: Scenario = 'standup') {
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

describe('renaming and deleting series', () => {
  it('opens from the series menu, renames, and refuses a name in use', async () => {
    const { db, user } = renderApp('#/meetings/1')
    db.series.push({ id: 91, name: 'Board', kind: 'other' })
    await user.click(await screen.findByRole('button', { name: 'Series: Team standup' }))
    await user.click(screen.getByRole('menuitem', { name: 'Rename or delete series…' }))
    const field = await screen.findByRole('textbox', { name: 'Name of series Team standup' })
    await user.clear(field)
    await user.type(field, 'Morning standup{Enter}')
    await waitFor(() => expect(db.series.find((s) => s.id === 90)?.name).toBe('Morning standup'))

    const renamed = await screen.findByRole('textbox', { name: 'Name of series Morning standup' })
    await user.clear(renamed)
    await user.type(renamed, 'board{Enter}')
    expect(await screen.findByText(/a series with that name exists already/i)).toBeInTheDocument()
    expect(renamed).toHaveValue('Morning standup')
  })

  it('says what goes with the series and keeps its meetings', async () => {
    const { db, user } = renderApp('#/settings/series')
    db.decisions.push({ id: 500, series_id: 90, number: 1, title: 'Ship on Friday', status: 'agreed', versions: [] })
    const meetings = db.meetings.length
    await user.click(await screen.findByRole('button', { name: 'Delete the series Team standup' }))
    const dialog = await screen.findByRole('dialog', { name: 'Delete the series “Team standup”?' })
    expect(within(dialog).getByText(/2 meetings and their summaries are kept/)).toBeInTheDocument()
    expect(within(dialog).getByText(/Its decision log with 1 decision is deleted/)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Delete series' }))
    expect(await screen.findByText('No series yet.')).toBeInTheDocument()
    expect(db.meetings).toHaveLength(meetings)
    expect(db.meetings.some((m) => m.series_id === 90)).toBe(false)
    expect(db.decisions.some((d) => d.series_id === 90)).toBe(false)
  })
  it('does not delete decisions that came while the question was open', async () => {
    const { db, user } = renderApp('#/settings/series')
    await user.click(await screen.findByRole('button', { name: 'Delete the series Team standup' }))
    const dialog = await screen.findByRole('dialog', { name: 'Delete the series “Team standup”?' })
    db.decisions.push({ id: 500, series_id: 90, number: 1, title: 'Ship on Friday', status: 'agreed', versions: [] })
    await user.click(within(dialog).getByRole('button', { name: 'Delete series' }))
    expect(await within(dialog).findByText(/Its decision log with 1 decision is deleted/)).toBeInTheDocument()
    expect(within(dialog).getByRole('alert')).toHaveTextContent('Not deleted')
    expect(db.series.some((s) => s.id === 90)).toBe(true)
  })
})

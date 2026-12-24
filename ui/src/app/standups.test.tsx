import { render, screen, within, waitFor } from '@testing-library/react'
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

describe('the standup log', () => {
  it('logs the updates the person keeps and marks a blocker said before', async () => {
    const { db, user } = renderApp('#/meetings/1')
    await user.click(await screen.findByRole('tab', { name: 'Standup' }))
    const block = await screen.findByRole('region', { name: 'Standup' })
    const kari = within(block).getByRole('group', { name: 'Kari' })
    expect(within(kari).getByRole('checkbox', { name: 'Done: Finished the export dialog' })).toBeChecked()
    await user.click(within(block).getByRole('checkbox', { name: 'Done: Reviewed the backup settings' }))
    await user.click(within(block).getByRole('button', { name: 'Add 3 to the standup log' }))
    await within(block).findByText('3 updates are in the standup log. Change the ticks to correct it.')
    expect(db.standupLogged.filter((e) => e.meeting_id === 1).map((e) => e.text)).toEqual([
      'Finished the export dialog',
      'Start on the migration script',
      'Still waiting for the test database',
    ])

    await user.click(screen.getByRole('button', { name: 'Standup log' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Team standup' })).toBeInTheDocument()
    expect(screen.getByText(/2 days logged · 2 people · 1 said before/)).toBeInTheDocument()
    expect(screen.getByText(/^Also said/)).toBeInTheDocument()
  })

  it('makes a new series a standup when its name says so', async () => {
    const { db, user } = renderApp('#/meetings/1?tab=decisions', 'default')
    await screen.findByRole('region', { name: 'Decisions' })
    await user.click(screen.getByRole('button', { name: 'Series: none' }))
    await user.click(screen.getByRole('menuitem', { name: 'New series…' }))
    await user.type(screen.getByRole('textbox', { name: 'Name of the series' }), 'Daily sync')
    expect(screen.getByRole('combobox', { name: 'Type of its meetings' })).toHaveDisplayValue('Standup')
    await user.click(screen.getByRole('button', { name: 'Create' }))
    expect(await screen.findByRole('tab', { name: 'Standup' })).toBeInTheDocument()
    expect(db.series.find((s) => s.name === 'Daily sync')?.kind).toBe('standup')

    window.location.hash = '#/settings/series'
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Type of Daily sync' }), 'General')
    await waitFor(() => expect(db.series.find((s) => s.name === 'Daily sync')?.kind).toBe('other'))
    window.location.hash = '#/meetings/1'
    expect(await screen.findByRole('tab', { name: /^Decisions/ })).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('tab', { name: 'Standup' })).not.toBeInTheDocument())
  })
})

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { openParticipants } from './openTab'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

function renderApp(hash: string) {
  const { server, db } = createMockServer('default')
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

describe('the keyboard after editing the top of a meeting', () => {
  const title = () => screen.findByTitle('Edit the title')

  it('is back on the title after Escape, and after Enter with and without a change', async () => {
    const { db, user } = renderApp('#/meetings/1')
    ;(await title()).focus()
    for (const keys of ['{Escape}', '{Enter}']) {
      await user.keyboard('{Enter}')
      expect(screen.getByRole('textbox', { name: 'Title' })).toHaveFocus()
      await user.keyboard(keys)
      expect(await title()).toHaveFocus()
    }
    await user.keyboard('{Enter}')
    await user.keyboard('Weekly sync in May{Enter}')
    await waitFor(() => expect(db.meetings.find((m) => m.id === 1)?.title).toBe('Weekly sync in May'))
    await waitFor(async () => expect(await title()).toHaveFocus())
    await waitFor(() => expect(document.activeElement).toHaveTextContent('Weekly sync in May'))
  })

  it('stays where the person went when that closed the title', async () => {
    const { user } = renderApp('#/meetings/1')
    ;(await title()).focus()
    await user.keyboard('{Enter}')
    await user.tab()
    expect(screen.queryByRole('textbox', { name: 'Title' })).not.toBeInTheDocument()
    expect(await title()).not.toHaveFocus()
    expect(document.body).not.toHaveFocus()
  })

  it('is back on the date after Escape, Cancel and Save', async () => {
    const { user } = renderApp('#/meetings/1')
    const date = () => screen.getByTitle('Change the start time')
    await title()
    date().focus()
    await user.keyboard('{Enter}')
    expect(screen.getByLabelText('Start time')).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(date()).toHaveFocus()

    await user.keyboard('{Enter}')
    screen.getByRole('button', { name: 'Cancel' }).focus()
    await user.keyboard('{Enter}')
    expect(date()).toHaveFocus()

    await user.keyboard('{Enter}')
    fireEvent.change(screen.getByLabelText('Start time'), { target: { value: '2026-05-04T10:00' } })
    screen.getByRole('button', { name: 'Save' }).focus()
    await user.keyboard('{Enter}')
    expect(date()).toHaveFocus()
  })

  it("stays in a participant's name after Enter, which saves it once", async () => {
    const { db, user } = renderApp('#/meetings/1')
    const people = await openParticipants(user)
    const field = people.getByRole('textbox', { name: 'Name of Speaker 1' })
    await user.clear(field)
    await user.type(field, 'Solveig{Enter}')
    expect(field).toHaveFocus()
    const saved = () => db.meetings.find((m) => m.id === 1)?.speakers.find((s) => s.label === 'Speaker 1')?.display_name
    await waitFor(() => expect(saved()).toBe('Solveig'))
    const { revision } = db
    await user.tab()
    expect(field).toHaveValue('Solveig')
    await new Promise((resolve) => setTimeout(resolve, 200))
    expect(db.revision).toBe(revision)
  })
})

describe('a meeting that waits to be processed', () => {
  it('speaks of another meeting only while there is one', async () => {
    const { db } = renderApp('#/meetings/7')
    expect(await screen.findByText('Queued, starts after the current meeting')).toBeInTheDocument()
    for (const job of db.jobs) if (job.meeting_id !== 7 && job.state === 'running') job.state = 'done'
    // Kept waiting: the mock would start it at once.
    db.revision += 1
    expect(await screen.findByText('Getting ready', { selector: 'article span' })).toBeInTheDocument()
    expect(screen.queryByText(/starts after the current meeting/)).not.toBeInTheDocument()
  })
})

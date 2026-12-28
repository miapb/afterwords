import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { MOCK_CONNECTION } from '../api/connection'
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
  vi.restoreAllMocks()
})

function renderApp(hash: string, scenario: Scenario = 'default') {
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


const side = async () => within(await screen.findByRole('region', { name: 'All meetings' }))
const row = async (name: RegExp) => (await side()).findByRole('button', { name })

describe('right click on a meeting in the side menu', () => {
  it('opens the meeting, and the menu works with the keyboard', async () => {
    const { user } = renderApp('#/')
    const design = await row(/^Design review/)
    design.focus()
    // Shift+F10 and the menu key come as the same event.
    fireEvent.contextMenu(design)
    const menu = screen.getByRole('menu', { name: /^Design review/ })
    expect(within(menu).getAllByRole('menuitem').map((item) => item.textContent)).toEqual(['Open', 'Archive', 'Delete'])
    expect(within(menu).getByRole('menuitem', { name: 'Open' })).toHaveFocus()
    await user.keyboard('{ArrowDown}')
    expect(within(menu).getByRole('menuitem', { name: 'Archive' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).toBeNull()
    expect(design).toHaveFocus()
    fireEvent.contextMenu(design)
    await user.keyboard('{Enter}')
    expect(window.location.hash).toBe('#/meetings/4')
  })

  it('asks before it deletes, and the delete can be undone', async () => {
    const { db, user } = renderApp('#/meetings/4')
    fireEvent.contextMenu(await row(/^Design review/))
    await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
    const ask = screen.getByRole('dialog', { name: 'Delete this meeting?' })
    expect(within(ask).getByRole('button', { name: 'Cancel' })).toHaveFocus()
    await user.click(within(ask).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog', { name: 'Delete this meeting?' })).toBeNull()

    fireEvent.contextMenu(await row(/^Design review/))
    await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
    await user.click(within(screen.getByRole('dialog', { name: 'Delete this meeting?' })).getByRole('button', { name: 'Delete' }))
    expect((await side()).queryByRole('button', { name: /^Design review/ })).toBeNull()
    // It was the meeting on the page.
    expect(window.location.hash).toBe('#/')
    await user.click(await screen.findByRole('button', { name: 'Undo' }))
    expect(await row(/^Design review/)).toBeInTheDocument()
    expect(db.meetings.some((m) => m.id === 4)).toBe(true)
  })

  it('archives', async () => {
    const { db, user } = renderApp('#/')
    fireEvent.contextMenu(await row(/^Design review/))
    await user.click(screen.getByRole('menuitem', { name: 'Archive' }))
    await waitFor(() => expect(db.meetings.find((m) => m.id === 4)?.archived_at).toBeTruthy())
    await waitFor(() => expect(screen.queryByRole('menu')).toBeNull())
    // Its row leaves the list; the keyboard goes on from the next one.
    expect(document.activeElement).toHaveAttribute('data-meeting')
    expect(document.activeElement).not.toHaveAttribute('data-meeting', '4')
  })

  it('does not delete a meeting that is being written out', async () => {
    const { user } = renderApp('#/meetings/2')
    const stop = await screen.findByRole('button', { name: 'Stop transcribing' })
    expect(stop).toBeVisible()
    const open = (await side()).getAllByRole('button').find((b) => b.getAttribute('aria-current'))
    if (!open) throw new Error('no meeting is marked as open')
    fireEvent.contextMenu(open)
    const remove = screen.getByRole('menuitem', { name: /^Delete/ })
    expect(remove).toHaveAccessibleName(/Wait until processing is done/)
    await user.click(remove)
    expect(screen.queryByRole('dialog', { name: 'Delete this meeting?' })).toBeNull()
  })

  it('leaves another meeting on the page, also after Undo', async () => {
    const { user } = renderApp('#/meetings/1')
    fireEvent.contextMenu(await row(/^Design review/))
    await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    expect(window.location.hash).toBe('#/meetings/1')
    await user.click(await screen.findByRole('button', { name: 'Undo' }))
    expect(await row(/^Design review/)).toBeInTheDocument()
    expect(window.location.hash).toBe('#/meetings/1')
  })

  it('closes the side menu that lies over the page, so that Undo can be reached', async () => {
    vi.spyOn(window, 'matchMedia').mockImplementation(
      (query) =>
        ({ matches: query.includes('max-width'), media: query, addEventListener: () => undefined, removeEventListener: () => undefined }) as unknown as MediaQueryList,
    )
    const { user } = renderApp('#/meetings/1')
    await screen.findByRole('button', { name: 'More actions' })
    await user.click(screen.getByRole('button', { name: 'Show meetings' }))
    fireEvent.contextMenu(await row(/^Design review/))
    await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    const undo = await screen.findByRole('button', { name: 'Undo' })
    expect(undo.closest('[inert]')).toBeNull()
    expect(undo.closest('[role="status"]')).toHaveFocus()
  })

  it('does not delete a meeting while a question about it is answered', async () => {
    const { db } = renderApp('#/')
    const [job] = db.jobs
    if (!job) throw new Error('no job to copy')
    db.jobs = [{ ...job, id: 900, meeting_id: 4, kind: 'ask', state: 'running' }]
    db.revision += 1
    await row(/^Design review/)
    await waitFor(async () => {
      fireEvent.contextMenu(await row(/^Design review/))
      expect(screen.getByRole('menuitem', { name: /^Delete/ })).toHaveAccessibleName(/Wait until the answer is written/)
    }, { timeout: 4000 })
  })

  it('stays open and says so when the archive fails', async () => {
    const { server, user } = renderApp('#/')
    fireEvent.contextMenu(await row(/^Design review/))
    server.use(http.patch(`${MOCK_CONNECTION.baseUrl}/meetings/:id`, () => HttpResponse.json({ detail: 'The disk is full.' }, { status: 500 })))
    await user.click(screen.getByRole('menuitem', { name: 'Archive' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Not saved')
  })
})

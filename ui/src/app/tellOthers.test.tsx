import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { resetClient } from '../api/client'
import type { Scenario } from '../mocks/data'
import { forgetOthersTold } from '../lib/toldOthers'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  vi.restoreAllMocks()
  forgetOthersTold()
  localStorage.clear()
})

function renderApp(scenario: Scenario, hash = '#/') {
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
  return { db, user: userEvent.setup(), clipboard: vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined) }
}

const LINE = 'Tell the others that you record'
const go = (hash: string) =>
  act(() => {
    window.location.hash = hash
  })
const sideMenu = () => screen.findByRole('navigation', { name: 'Meetings and settings' })

async function openRunning() {
  const app = renderApp('recording')
  const id = app.db.recording?.meetingId
  if (id == null) throw new Error('nothing records')
  go(`#/meetings/${String(id)}`)
  await screen.findByText(LINE)
  return { ...app, id }
}

describe('the reminder to tell the others about a recording', () => {
  it.each<[string, Scenario, (user: UserEvent) => Promise<void>]>([
    ['the side menu', 'default', async (user) => user.click(await within(await sideMenu()).findByRole('button', { name: 'New recording' }))],
    [
      'a series',
      'standup',
      async (user) => {
        await user.click(await within(await sideMenu()).findByRole('button', { name: 'Choose a type or series to record' }))
        await user.click(await screen.findByRole('menuitem', { name: /^Team standup/ }))
      },
    ],
    ['the first front page', 'empty', async (user) => user.click(await within(await screen.findByRole('main')).findByRole('button', { name: 'New recording' }))],
  ])('shows for a recording started from %s, and leaves the focus alone', async (_, scenario, start) => {
    const { db, user } = renderApp(scenario)
    await start(user)
    const line = await screen.findByText(LINE)
    expect(db.recording).not.toBeNull()
    expect(line).toHaveAttribute('role', 'status')
    expect(line.parentElement).not.toContainElement(document.activeElement as HTMLElement)
  })

  it('goes away when the notice is copied, with the same sentence as in Settings', async () => {
    const { user, clipboard, id } = await openRunning()
    screen.getByRole('button', { name: 'Copy notice' }).focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(screen.queryByText(LINE)).not.toBeInTheDocument())
    // Shown in the bar, and read out from where the line was.
    const copied = screen.getAllByText('Recording notice copied')
    expect(copied.filter((el) => el.getAttribute('role') === 'status')).toHaveLength(1)
    // The keyboard goes on from the line under the title.
    expect(document.body).not.toHaveFocus()

    go('#/settings/recording')
    await user.click(await screen.findByRole('button', { name: 'Copy notice' }))
    expect(clipboard).toHaveBeenCalledTimes(2)
    expect(clipboard.mock.calls[1]).toEqual(clipboard.mock.calls[0])

    go(`#/meetings/${String(id)}`)
    await screen.findByRole('textbox', { name: 'Your notes' })
    expect(screen.queryByText(LINE)).not.toBeInTheDocument()
  })

  it('stays, and says why, when the notice could not be copied', async () => {
    const { user, clipboard } = await openRunning()
    clipboard.mockRejectedValue(new Error('no'))
    await user.click(screen.getByRole('button', { name: 'Copy notice' }))
    expect(await screen.findByText('Not copied: the clipboard could not be written.')).toBeInTheDocument()
    expect(screen.getByText(LINE)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Close the reminder' }))
    expect(screen.queryByText(/^Not copied/)).not.toBeInTheDocument()
  })

  it('goes away also when nothing can be stored', async () => {
    const { user } = await openRunning()
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('full')
    })
    await user.click(screen.getByRole('button', { name: 'Close the reminder' }))
    expect(screen.queryByText(LINE)).not.toBeInTheDocument()
  })

  it('goes away when the notice is copied from the menu', async () => {
    const { user } = await openRunning()
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: /Copy recording notice/ }))
    await waitFor(() => expect(screen.queryByText(LINE)).not.toBeInTheDocument())
  })

  it('can be closed for this recording, and comes back for the next', async () => {
    const { db, user } = await openRunning()
    await user.click(screen.getByRole('button', { name: 'Close the reminder' }))
    expect(screen.queryByText(LINE)).not.toBeInTheDocument()
    // The recording ends, and its meeting's number is given to the next one, as after a delete.
    const next = db.recording
    db.recording = null
    await screen.findByRole('button', { name: 'New recording' }, { timeout: 5000 })
    expect(screen.queryByText(LINE)).not.toBeInTheDocument()
    db.recording = next
    expect(await screen.findByText(LINE, {}, { timeout: 5000 })).toBeInTheDocument()
  })

  it('stays away when it is turned off in Settings', async () => {
    const { db, user, id } = await openRunning()
    go('#/settings/recording')
    const choice = await screen.findByRole('checkbox', { name: 'Remind me to tell the others' })
    expect(choice).toBeChecked()
    await user.click(choice)
    await waitFor(() => expect(db.settings.remind_to_tell_others).toBe(false))
    go(`#/meetings/${String(id)}`)
    await screen.findByRole('textbox', { name: 'Your notes' })
    expect(screen.queryByText(LINE)).not.toBeInTheDocument()
  })
})

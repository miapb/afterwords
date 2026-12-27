import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  vi.restoreAllMocks()
  window.location.hash = ''
  localStorage.clear()
})

function renderApp(hash: string) {
  const { server } = createMockServer('default')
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

const narrow = () =>
  vi.spyOn(window, 'matchMedia').mockImplementation(
    (query: string) =>
      ({ matches: query.includes('max-width'), media: query, addEventListener: () => undefined, removeEventListener: () => undefined }) as unknown as MediaQueryList,
  )

const TITLE = 'Weekly sync: release planning'
const title = () => screen.findByRole('button', { name: TITLE })
const menu = () => screen.getByRole('navigation', { name: 'Meetings and settings' })
const row = (name: RegExp) => within(menu()).findByRole('button', { name })

describe('F6 between the side menu and the page', () => {
  it('goes from the list to the opened meeting and back to its row', async () => {
    const { user } = renderApp('#/meetings/3')
    const mine = await row(/^Weekly sync: release planning/)
    mine.focus()
    await user.keyboard('{Enter}')
    await title()
    expect(mine).toHaveFocus()
    await user.keyboard('{F6}')
    expect(await title()).toHaveFocus()
    await user.keyboard('{F6}')
    expect(mine).toHaveFocus()
    // Ready for the next meeting.
    await user.keyboard('{ArrowDown}')
    expect(menu()).toContainElement(document.activeElement as HTMLElement)
    expect(mine).not.toHaveFocus()
  })

  it('leaves the notes with what was typed, and types nothing itself', async () => {
    const { user } = renderApp('#/meetings/1?tab=notes')
    const notes = await screen.findByRole<HTMLTextAreaElement>('textbox', { name: 'Your notes' })
    const mine = await row(/^Weekly sync: release planning/)
    await user.click(notes)
    await user.keyboard('Call Kari{F6}')
    expect(mine).toHaveFocus()
    expect(notes.value).toContain('Call Kari')
  })

  it('goes to the page itself where there is no meeting, and to the results of a search', async () => {
    const { user } = renderApp('#/action-items')
    await row(/^Weekly sync: release planning/)
    await user.keyboard('{F6}')
    expect(menu()).toContainElement(document.activeElement as HTMLElement)
    await user.keyboard('{F6}')
    expect(screen.getByRole('main')).toHaveFocus()
    window.location.hash = '#/?q=export'
    await screen.findByRole('region', { name: TITLE })
    await user.keyboard('{F6}')
    expect(document.activeElement).toHaveAttribute('data-search-result')
  })

  it('opens the menu of a narrow window and closes it again, but not behind a dialog', async () => {
    narrow()
    const { user } = renderApp('#/meetings/1')
    await title()
    const mine = await row(/^Weekly sync: release planning/)
    const dialog = document.body.appendChild(document.createElement('dialog'))
    dialog.setAttribute('open', '')
    await user.keyboard('{F6}')
    expect(menu()).not.toHaveAttribute('data-open')
    dialog.remove()

    await user.keyboard('{F6}')
    expect(menu()).toHaveAttribute('data-open')
    expect(mine).toHaveFocus()
    await user.keyboard('{F6}')
    expect(menu()).not.toHaveAttribute('data-open')
    expect(await title()).toHaveFocus()
    // Its own button still goes to the search box.
    await user.keyboard('{Control>}k{/Control}')
    expect(within(menu()).getByRole('searchbox')).toHaveFocus()
  })

  it('saves a name typed in the participants panel it closes', async () => {
    vi.spyOn(window, 'matchMedia').mockImplementation(
      (query: string) =>
        ({ matches: /max-width|reduced-motion/.test(query), media: query, addEventListener: () => undefined, removeEventListener: () => undefined }) as unknown as MediaQueryList,
    )
    const { user } = renderApp('#/meetings/1')
    await user.click(await screen.findByRole('button', { name: /^Participants: / }))
    const panel = await screen.findByRole('dialog', { name: 'Participants' })
    const field = await within(panel).findByRole('textbox', { name: 'Name of Speaker 1' })
    await user.clear(field)
    await user.type(field, 'Kari')
    await user.keyboard('{F6}')
    expect(menu()).toHaveAttribute('data-open')
    expect(panel).not.toBeInTheDocument()
    expect(await screen.findByRole('button', { name: /^Participants: .*Kari/, hidden: true })).toBeInTheDocument()
  })

  it('goes to the list in a menu that is open already, and once while the key is held', async () => {
    narrow()
    const { user } = renderApp('#/meetings/1')
    await title()
    const mine = await row(/^Weekly sync: release planning/)
    await user.keyboard('{F6}')
    mine.blur()
    await user.keyboard('{F6}')
    expect(mine).toHaveFocus()
    fireEvent.keyDown(mine, { key: 'F6', repeat: true })
    expect(mine).toHaveFocus()
    expect(menu()).toHaveAttribute('data-open')
  })

  it('brings back a side menu that was hidden', async () => {
    const { user } = renderApp('#/meetings/1')
    await title()
    await user.click(await screen.findByRole('button', { name: 'Hide the side menu' }))
    await waitFor(() => expect(screen.queryByRole('navigation', { name: 'Meetings and settings' })).toBeNull())
    await user.keyboard('{F6}')
    await waitFor(() => expect(menu()).toContainElement(document.activeElement as HTMLElement))
    expect(await row(/^Weekly sync: release planning/)).toHaveFocus()
  })
})

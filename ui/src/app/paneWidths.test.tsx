import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { PANE_WIDTHS_KEY } from '../lib/paneWidths'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null
const initialWidth = window.innerWidth

beforeAll(() => {
  // jsdom has no pointer capture.
  HTMLElement.prototype.setPointerCapture = () => undefined
})

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
  setWindowWidth(initialWidth)
  vi.restoreAllMocks()
})

function setWindowWidth(width: number) {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
  window.dispatchEvent(new Event('resize'))
}

/** Media queries as a window of this width would answer them; jsdom answers none. */
function mockWidth(width: number) {
  setWindowWidth(width)
  vi.spyOn(window, 'matchMedia').mockImplementation((query: string) => {
    const max = /max-width: (\d+)px/.exec(query)
    return {
      matches: max ? width <= Number(max[1]) : false,
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    } as unknown as MediaQueryList
  })
}

function renderApp(hash = '#/meetings/1') {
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
  return { user: userEvent.setup(), root: () => view.container.firstElementChild as HTMLElement }
}

const sidebarHandle = () => screen.findByRole('separator', { name: 'Resize meeting list' })
const drawerHandle = () => screen.findByRole('separator', { name: 'Resize transcript' })
const token = (root: HTMLElement, name: string) => root.style.getPropertyValue(name)
const saved = () => JSON.parse(localStorage.getItem(PANE_WIDTHS_KEY) ?? 'null') as unknown

describe('resizing the side panes', () => {
  it('resizes the meeting list with the keyboard within its limits, and resets it', async () => {
    setWindowWidth(1600)
    const { user, root } = renderApp()
    const handle = await sidebarHandle()
    expect(handle).toHaveAttribute('aria-orientation', 'vertical')
    expect(handle).toHaveAttribute('aria-valuenow', '300')
    expect(handle).toHaveAttribute('aria-valuemin', '240')
    expect(handle).toHaveAttribute('aria-valuemax', '480')
    expect(token(root(), '--sidebar-width')).toBe('300px')

    handle.focus()
    await user.keyboard('{ArrowRight}')
    expect(handle).toHaveAttribute('aria-valuenow', '316')
    await user.keyboard('{Shift>}{ArrowLeft}{/Shift}')
    expect(handle).toHaveAttribute('aria-valuenow', '268')
    await user.keyboard('{End}')
    expect(handle).toHaveAttribute('aria-valuenow', '480')
    await user.keyboard('{ArrowRight}')
    expect(handle).toHaveAttribute('aria-valuenow', '480')
    expect(token(root(), '--sidebar-width')).toBe('480px')
    await user.keyboard('{Home}{ArrowLeft}')
    expect(handle).toHaveAttribute('aria-valuenow', '240')
    await user.keyboard('{Enter}')
    expect(handle).toHaveAttribute('aria-valuenow', '300')
    expect(handle).toHaveFocus()
  })

  it('widens the transcript with Left, as the divider moves left, and resets it on double-click', async () => {
    setWindowWidth(1600)
    const { user, root } = renderApp()
    const handle = await drawerHandle()
    expect(handle).toHaveAttribute('aria-valuenow', '360')
    expect(handle).toHaveAttribute('aria-valuemax', '640')
    handle.focus()
    await user.keyboard('{ArrowLeft}{ArrowLeft}')
    expect(handle).toHaveAttribute('aria-valuenow', '392')
    expect(token(root(), '--drawer-width')).toBe('392px')
    await user.keyboard('{ArrowRight}')
    expect(handle).toHaveAttribute('aria-valuenow', '376')
    await user.dblClick(handle)
    expect(handle).toHaveAttribute('aria-valuenow', '360')
  })

  it('keeps the widths for the next start, and ignores stored values it cannot use', async () => {
    setWindowWidth(1600)
    const first = renderApp()
    const handle = await sidebarHandle()
    handle.focus()
    await first.user.keyboard('{End}')
    expect(saved()).toEqual({ sidebar: 480, drawer: 360 })
    stop?.()

    const second = renderApp()
    expect(await sidebarHandle()).toHaveAttribute('aria-valuenow', '480')
    expect(token(second.root(), '--sidebar-width')).toBe('480px')
    stop?.()

    localStorage.setItem(PANE_WIDTHS_KEY, '{"sidebar":2000,"drawer":"wide"}')
    renderApp()
    expect(await sidebarHandle()).toHaveAttribute('aria-valuenow', '300')
    expect(await drawerHandle()).toHaveAttribute('aria-valuenow', '360')
  })

  it('narrows the panes to fit a narrower window and gives them back when it grows', async () => {
    localStorage.setItem(PANE_WIDTHS_KEY, '{"sidebar":480,"drawer":640}')
    setWindowWidth(1700)
    const { root } = renderApp()
    const sidebar = await sidebarHandle()
    const drawer = await drawerHandle()
    expect(drawer).toHaveAttribute('aria-valuenow', '640')

    act(() => setWindowWidth(1440))
    expect(sidebar).toHaveAttribute('aria-valuenow', '480')
    expect(drawer).toHaveAttribute('aria-valuenow', '460')
    expect(drawer).toHaveAttribute('aria-valuemax', '460')
    expect(token(root(), '--drawer-width')).toBe('460px')

    act(() => setWindowWidth(1100))
    expect(sidebar).toHaveAttribute('aria-valuenow', '300')
    expect(drawer).toHaveAttribute('aria-valuenow', '300')

    act(() => setWindowWidth(1700))
    expect(sidebar).toHaveAttribute('aria-valuenow', '480')
    expect(drawer).toHaveAttribute('aria-valuenow', '640')
    expect(saved()).toEqual({ sidebar: 480, drawer: 640 })
  })

  it('shows no handles, and leaves the widths alone, where the panes lie over the page', async () => {
    localStorage.setItem(PANE_WIDTHS_KEY, '{"sidebar":480,"drawer":640}')
    mockWidth(760)
    const { root } = renderApp()
    await screen.findByRole('button', { name: 'Show meetings' })
    expect(screen.queryByRole('separator')).not.toBeInTheDocument()
    expect(token(root(), '--sidebar-width')).toBe('')
    expect(token(root(), '--drawer-width')).toBe('')
  })

  it('keeps the sidebar handle while only the drawer lies over the page', async () => {
    mockWidth(1000)
    const { root } = renderApp()
    expect(await sidebarHandle()).toBeInTheDocument()
    expect(screen.queryByRole('separator', { name: 'Resize transcript' })).not.toBeInTheDocument()
    expect(token(root(), '--drawer-width')).toBe('')
  })

  it('follows a pointer drag and keeps the width when it is let go', async () => {
    setWindowWidth(1600)
    const { root } = renderApp()
    const sidebar = await sidebarHandle()
    fireEvent.pointerDown(sidebar, { pointerId: 1, button: 0, clientX: 300 })
    expect(document.documentElement).toHaveAttribute('data-resizing')
    fireEvent.pointerMove(sidebar, { pointerId: 1, clientX: 380 })
    await waitFor(() => expect(token(root(), '--sidebar-width')).toBe('380px'))
    // Only the token moves during the drag; the stored width follows on release.
    expect(sidebar).toHaveAttribute('aria-valuenow', '300')
    fireEvent.pointerMove(sidebar, { pointerId: 1, clientX: 900 })
    fireEvent.pointerUp(sidebar, { pointerId: 1, clientX: 900 })
    expect(document.documentElement).not.toHaveAttribute('data-resizing')
    expect(sidebar).toHaveAttribute('aria-valuenow', '480')
    expect(token(root(), '--sidebar-width')).toBe('480px')
    expect(saved()).toEqual({ sidebar: 480, drawer: 360 })

    const drawer = await drawerHandle()
    fireEvent.pointerDown(drawer, { pointerId: 2, button: 0, clientX: 1000 })
    fireEvent.pointerMove(drawer, { pointerId: 2, clientX: 900 })
    fireEvent.pointerUp(drawer, { pointerId: 2, clientX: 900 })
    expect(drawer).toHaveAttribute('aria-valuenow', '460')
  })

  it('keeps a stored width the window cannot fit when the handle is only clicked', async () => {
    localStorage.setItem(PANE_WIDTHS_KEY, '{"sidebar":480,"drawer":640}')
    setWindowWidth(1440)
    renderApp()
    const drawer = await drawerHandle()
    expect(drawer).toHaveAttribute('aria-valuenow', '460')
    fireEvent.pointerDown(drawer, { pointerId: 1, button: 0, clientX: 900 })
    fireEvent.pointerUp(drawer, { pointerId: 1, clientX: 900 })
    expect(saved()).toEqual({ sidebar: 480, drawer: 640 })
  })

  it('leaves keys with Alt, Ctrl or Meta to the browser', async () => {
    setWindowWidth(1600)
    const { user } = renderApp()
    const handle = await sidebarHandle()
    handle.focus()
    await user.keyboard('{Alt>}{ArrowLeft}{/Alt}{Control>}{End}{/Control}')
    expect(handle).toHaveAttribute('aria-valuenow', '300')
  })

  it('puts the width back when the drag is cancelled', async () => {
    setWindowWidth(1600)
    const { root } = renderApp()
    const sidebar = await sidebarHandle()
    fireEvent.pointerDown(sidebar, { pointerId: 1, button: 0, clientX: 300 })
    fireEvent.pointerMove(sidebar, { pointerId: 1, clientX: 400 })
    fireEvent.pointerCancel(sidebar, { pointerId: 1 })
    expect(token(root(), '--sidebar-width')).toBe('300px')
    expect(sidebar).toHaveAttribute('aria-valuenow', '300')
    expect(saved()).toBeNull()
  })
})

describe('resizing the tags in the side menu', () => {
  const tags = () => screen.findByRole('region', { name: 'Tags' })
  const fold = async () => within(await tags()).getByRole('button', { name: 'Tags' })
  const rows = async () => within(await tags()).queryAllByRole('button', { pressed: false }).length

  // jsdom lays nothing out: the tags are as tall as their style says, or 180, and the meetings get the rest of 480.
  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
      const own = document.querySelector<HTMLElement>('nav section[class*="tags"]')
      const folded = own?.querySelector('h2 [aria-expanded="false"]') != null
      const height = Number.parseInt(own?.style.height ?? '', 10) || (folded ? 30 : 180)
      if (this === own) return height
      return this.hasAttribute('data-side-list') ? 480 - height : 0
    })
  })

  it('gives the tags the room that is dragged, keeps it, and goes back on double-click', async () => {
    const { user } = renderApp()
    const handle = await screen.findByRole('separator', { name: 'Resize tags' })
    expect(handle).toHaveAttribute('aria-orientation', 'horizontal')
    expect(handle).toHaveAttribute('aria-valuenow', '180')
    expect(handle).toHaveAttribute('aria-valuemax', '360')
    expect(await rows()).toBe(4)

    fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientY: 500 })
    fireEvent.pointerMove(handle, { pointerId: 1, clientY: 440 })
    fireEvent.pointerUp(handle, { pointerId: 1, clientY: 440 })
    expect((await tags()).style.height).toBe('240px')
    expect(await rows()).toBeGreaterThan(4)
    expect(localStorage.getItem('meetingnotes.tagsHeight')).toBe('240')

    await user.dblClick(handle)
    expect((await tags()).style.height).toBe('')
    expect(await rows()).toBe(4)
  })

  it('folds the tags when dragged down to their heading, and opens them again', async () => {
    renderApp()
    const handle = await screen.findByRole('separator', { name: 'Resize tags' })
    fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientY: 500 })
    fireEvent.pointerMove(handle, { pointerId: 1, clientY: 800 })
    fireEvent.pointerUp(handle, { pointerId: 1, clientY: 800 })
    expect(await fold()).toHaveAttribute('aria-expanded', 'false')
    expect((await tags()).style.height).toBe('')

    fireEvent.pointerDown(handle, { button: 0, pointerId: 2, clientY: 600 })
    fireEvent.pointerMove(handle, { pointerId: 2, clientY: 500 })
    fireEvent.pointerUp(handle, { pointerId: 2, clientY: 500 })
    expect(await fold()).toHaveAttribute('aria-expanded', 'true')
  })

  it('changes nothing on a click without a drag', async () => {
    renderApp()
    const handle = await screen.findByRole('separator', { name: 'Resize tags' })
    fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientY: 500 })
    fireEvent.pointerUp(handle, { pointerId: 1, clientY: 500 })
    expect((await tags()).style.height).toBe('')
    expect(localStorage.getItem('meetingnotes.tagsHeight')).toBeNull()
  })
})

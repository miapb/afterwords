import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { ZOOM_KEY } from '../lib/zoom'
import { WindowZoom } from './WindowZoom'

const shell = vi.hoisted(() => ({
  width: 1280,
  resized: (): unknown => undefined,
  setZoom: vi.fn<(zoom: number) => Promise<void>>(() => Promise.resolve()),
}))
vi.mock('@tauri-apps/api/webview', () => ({ getCurrentWebview: () => ({ setZoom: shell.setZoom }) }))
vi.mock('@tauri-apps/api/window', () => ({
  getCurrentWindow: () => ({
    // A screen that Windows shows at 150 %.
    innerSize: () => Promise.resolve({ width: shell.width * 1.5, height: 1230 }),
    scaleFactor: () => Promise.resolve(1.5),
    onResized: (handler: () => void) => {
      shell.resized = handler
      return Promise.resolve(() => undefined)
    },
  }),
}))

const press = (key: string) => fireEvent.keyDown(document.body, { key, ctrlKey: true })
const zoom = () => shell.setZoom.mock.lastCall?.[0]
const wait = () =>
  act(() => {
    vi.advanceTimersByTime(1000)
  })
const resize = (width: number) => {
  shell.width = width
  act(() => {
    shell.resized()
  })
}

async function open() {
  const view = render(<WindowZoom />)
  await waitFor(() => expect(shell.setZoom).toHaveBeenCalled())
  return view
}

beforeEach(() => {
  shell.width = 1280
  shell.setZoom.mockClear()
  localStorage.clear()
})
afterEach(() => vi.useRealTimers())

describe('the zoom keys of the desktop window', () => {
  it('make everything bigger and smaller, and say the size', async () => {
    await open()
    expect(zoom()).toBe(1)
    expect(press('+')).toBe(false)
    expect(zoom()).toBe(1.1)
    expect(screen.getByRole('status')).toHaveTextContent('Size 110%')
    press('0')
    press('-')
    expect(zoom()).toBe(0.9)
    expect(screen.getByRole('status')).toHaveTextContent('Size 90%')
  })

  it('say the size only for a moment', async () => {
    await open()
    vi.useFakeTimers()
    press('+')
    wait()
    press('+')
    wait()
    expect(screen.getByRole('status')).toHaveTextContent('Size 125%')
    wait()
    expect(screen.getByRole('status')).toBeEmptyDOMElement()
  })

  it('are remembered when the app opens again', async () => {
    const { unmount } = await open()
    press('+')
    press('+')
    unmount()
    shell.setZoom.mockClear()
    await open()
    expect(zoom()).toBe(1.25)
    expect(screen.getByRole('status')).toBeEmptyDOMElement()
  })

  it('never make it too big for the window, which gets the chosen size back when it grows', async () => {
    localStorage.setItem(ZOOM_KEY, '1.5')
    await open()
    expect(zoom()).toBe(1.5)
    resize(800)
    await waitFor(() => expect(zoom()).toBe(1.1))
    press('+')
    expect(zoom()).toBe(1.1)
    resize(0)
    resize(1280)
    await waitFor(() => expect(zoom()).toBe(1.5))
    resize(800)
    await waitFor(() => expect(zoom()).toBe(1.1))
    press('-')
    expect(zoom()).toBe(1)
    expect(localStorage.getItem(ZOOM_KEY)).toBeNull()
  })
})

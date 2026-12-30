import '@testing-library/jest-dom/vitest'
import { configure } from '@testing-library/react'
import { requests } from '../mocks/requests'

// How long findBy and waitFor wait: normally a page is there in half a second, on a busy computer after four.
configure({ asyncUtilTimeout: 10_000 })

// jsdom lacks these browser APIs; small stand-ins are enough for the components under test.
Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }),
})

Object.assign(HTMLDialogElement.prototype, {
  showModal(this: HTMLDialogElement) {
    this.setAttribute('open', '')
    // As in a browser: focus moves in, and Escape closes the dialog.
    this.querySelector<HTMLElement>('[autofocus], button')?.focus()
    if (!this.dataset.escape) {
      this.dataset.escape = 'closes'
      this.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && this.open) this.close()
      })
    }
  },
  close(this: HTMLDialogElement) {
    this.removeAttribute('open')
    this.dispatchEvent(new Event('close'))
  },
})

Object.assign(HTMLElement.prototype, { showPopover: () => undefined, hidePopover: () => undefined })

Element.prototype.scrollIntoView = () => undefined

// A request that comes when no mock service listens, such as notes that are saved while a test ends, goes nowhere:
// a service that runs on this computer must not get it.
const send = globalThis.fetch
globalThis.fetch = (...request) => (requests.listens() ? send(...request) : Promise.reject(new TypeError('Failed to fetch')))

afterEach(() => {
  expect(requests.unanswered.splice(0), 'requests that the mock service has no answer for').toEqual([])
})

// Tests talk to the MSW mock service, never to a configured one.
vi.mock('../api/connection', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/connection')>()
  return { ...actual, getConnection: () => Promise.resolve(actual.MOCK_CONNECTION) }
})

Element.prototype.scrollIntoView = () => undefined

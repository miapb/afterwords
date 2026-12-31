import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import type { Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { PhoneStart } from '../phone/PhoneStart'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

beforeEach(() => {
  vi.stubEnv('VITE_PHONE', '1')
})

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
  vi.unstubAllEnvs()
})

function renderApp(hash: string, { scenario = 'default', start = 'done' }: { scenario?: Scenario; start?: string } = {}) {
  const { server, db } = createMockServer(scenario)
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  window.location.hash = hash
  localStorage.setItem('start', start)
  const client = createQueryClient()
  const view = render(
    <Providers client={client}>
      <PhoneStart>
        <App />
      </PhoneStart>
    </Providers>,
  )
  stop = () => {
    view.unmount()
    client.clear()
    server.close()
  }
  return { db, user: userEvent.setup() }
}

const tabs = () => screen.findByRole('navigation', { name: 'Parts of the app' })

describe('the app on a phone', () => {
  it('starts with the welcome and the two things a recording needs', async () => {
    const { user } = renderApp('#/', { start: 'welcome' })
    await user.click(await screen.findByRole('button', { name: 'Get started' }))
    expect(await screen.findByRole('heading', { name: 'Let AfterWords hear you' })).toBeVisible()
    await user.click(await screen.findByRole('button', { name: 'Open AfterWords' }))
    expect(await tabs()).toBeVisible()
  })

  it('has its parts at the bottom, each a page of its own', async () => {
    const { user } = renderApp('#/')
    const bar = await tabs()
    expect(within(bar).getByRole('link', { name: 'Home' })).toHaveAttribute('aria-current', 'page')
    await user.click(within(bar).getByRole('link', { name: 'Meetings' }))
    const list = await screen.findByRole('navigation', { name: 'Meetings and settings' })
    await user.click(await within(list).findByRole('button', { name: /^Weekly sync/ }))
    expect(await screen.findByRole('heading', { name: /^Weekly sync/ })).toBeVisible()
    act(() => {
      window.location.hash = '#/decisions'
    })
    await waitFor(async () => {
      expect(within(await tabs()).getByRole('link', { name: 'Decisions' })).toHaveAttribute('aria-current', 'page')
    })
  })

  it('reminds to tell the others before it records', async () => {
    const { db, user } = renderApp('#/')
    await user.click(await within(await tabs()).findByRole('button', { name: 'New recording' }))
    const dialog = await screen.findByRole('dialog', { name: 'Tell the others first' })
    expect(db.recording).toBeNull()
    await user.click(within(dialog).getByRole('button', { name: 'Start recording' }))
    await waitFor(() => {
      expect(db.recording).not.toBeNull()
    })
  })

  it('leaves out the settings that belong to a PC', async () => {
    renderApp('#/settings')
    const menu = await screen.findByRole('navigation', { name: 'Settings sections' })
    expect(within(menu).getByRole('button', { name: /engine/i })).toBeVisible()
    for (const name of ['Speaker labels', 'Backup', 'Updates']) expect(within(menu).queryByText(name)).toBeNull()
  })

  it('offers no engine that cannot run there', async () => {
    renderApp('#/settings/engines')
    const engines = await screen.findByRole('combobox', { name: 'Engine' })
    expect(within(engines).getByRole('option', { name: /Claude/ })).toBeInTheDocument()
    expect(within(engines).queryByRole('option', { name: /Ollama|this PC/ })).toBeNull()
  })
})

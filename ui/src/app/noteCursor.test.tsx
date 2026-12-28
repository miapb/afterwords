import { render, screen, waitFor } from '@testing-library/react'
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
  return { db, user: userEvent.setup() }
}


describe('the cursor in your notes', () => {
  it('stays where it is when they are saved', async () => {
    const { db, user } = renderApp('#/meetings/9', 'recording')
    const text = await screen.findByRole<HTMLTextAreaElement>('textbox', { name: 'Your notes' })
    await user.clear(text)
    await user.type(text, 'Ask the oven')
    await user.type(text, 'about ', { initialSelectionStart: 4, initialSelectionEnd: 4 })
    await waitFor(() => expect(db.meetings.some((m) => m.note === 'Ask about the oven')).toBe(true), { timeout: 3000 })
    await new Promise((resolve) => setTimeout(resolve, 100))
    expect(text.selectionStart).toBe(10)
  })
})

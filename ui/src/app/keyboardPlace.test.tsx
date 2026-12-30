import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { delay, http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import type { MockDb } from '../mocks/data'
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

function renderApp(hash: string, prepare?: (db: MockDb) => void) {
  const { server, db } = createMockServer('default')
  prepare?.(db)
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

const main = () => screen.getByRole('main')
/** The line under a meeting's title: when it was, and what the app is doing with it. */
const stateLine = () => document.getElementById('meeting-state')

/** As somebody who only uses the keyboard. */
async function press(user: ReturnType<typeof userEvent.setup>, element: HTMLElement) {
  act(() => element.focus())
  await user.keyboard('{Enter}')
}

describe('the keyboard when another page opens', () => {
  it('goes on in the meeting that a link on the front page opened', async () => {
    const { user } = renderApp('#/')
    await press(user, await screen.findByRole('link', { name: /^Latest meeting/ }))
    await waitFor(() => expect(main()).toHaveFocus())
    expect(window.location.hash).toMatch(/^#\/meetings\//)
    await user.tab()
    expect(main()).toContainElement(document.activeElement as HTMLElement)
  })

  it('goes on in the action items, and in a meeting opened there', async () => {
    const { user } = renderApp('#/')
    await press(user, await screen.findByRole('link', { name: /open action items$/ }))
    await waitFor(() => expect(main()).toHaveFocus())
    const [link] = await within(main()).findAllByRole('link', { name: 'Planning workshop' })
    if (!link) throw new Error('no link to the meeting')
    await press(user, link)
    await waitFor(() => expect(main()).toHaveFocus())
    expect(window.location.hash).toMatch(/^#\/meetings\//)
  })

  it('goes on in Settings, and back in the meetings', async () => {
    const { user } = renderApp('#/')
    await press(user, await screen.findByRole('button', { name: 'Settings' }))
    await waitFor(() => expect(main()).toHaveFocus())
    await press(user, screen.getByRole('button', { name: 'Back to meetings' }))
    await waitFor(() => expect(main()).toHaveFocus())
  })
})

describe('the keyboard after a button that goes away', () => {
  it('goes to what the app is doing, after Stop transcribing and Transcribe now', async () => {
    const { user } = renderApp('#/meetings/2')
    await press(user, await screen.findByRole('button', { name: 'Stop transcribing' }))
    const again = await screen.findByRole('button', { name: 'Transcribe now' })
    await waitFor(() => expect(stateLine()).toHaveFocus())
    await press(user, again)
    await waitFor(() => expect(again).not.toBeInTheDocument())
    await waitFor(() => expect(stateLine()).toHaveFocus())
  })

  it.each([
    ['Retry', 3],
    ['Try again', 8],
  ])('goes to what the app is doing, after %s', async (name, meeting) => {
    const { user } = renderApp(`#/meetings/${String(meeting)}`)
    const button = await screen.findByRole('button', { name })
    await press(user, button)
    await waitFor(() => expect(button).not.toBeInTheDocument())
    await waitFor(() => expect(stateLine()).toHaveFocus())
  })

  it('stays on Retry while it waits, and when the new try is refused', async () => {
    const { server, user } = renderApp('#/meetings/3')
    server.use(
      http.post('*/meetings/:id/retry', async () => {
        await delay(200)
        return HttpResponse.json({ detail: 'Wait until the backup is done.' }, { status: 409 })
      }),
    )
    const button = await screen.findByRole('button', { name: 'Retry' })
    await press(user, button)
    // A browser takes the focus off a disabled button.
    await waitFor(() => expect(button).toHaveTextContent('Retrying…'))
    expect(button).toBeEnabled()
    expect(await screen.findByText(/Wait until the backup is done/)).toBeInTheDocument()
    expect(button).toHaveFocus()
  })
})

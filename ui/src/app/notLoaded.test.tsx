import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { MOCK_CONNECTION } from '../api/connection'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { openNotes } from './openTab'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

/** Every request to `path` fails until `mend` is called. */
function renderApp(hash: string, path: string) {
  const { server, db } = createMockServer('default')
  let broken = true
  server.use(
    http.get(`${MOCK_CONNECTION.baseUrl}${path}`, () =>
      broken ? HttpResponse.json({ detail: 'the file could not be read' }, { status: 409 }) : undefined,
    ),
  )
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
  const mend = () => {
    broken = false
  }
  return { db, mend, user: userEvent.setup() }
}

const line = async (text: string) => {
  const said = await screen.findByText(text)
  expect(said).toHaveAttribute('role', 'alert')
  const box = said.parentElement
  if (!box) throw new Error('the line stands alone')
  return within(box).findByRole('button', { name: 'Try again' })
}

const picture = () => new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1])], 'shot.png', { type: 'image/png' })

describe('what could not be loaded says so', () => {
  it('for the tags in the side menu, also when the next try fails', async () => {
    const { mend, user } = renderApp('#/', '/tags')
    const again = await line('The tags could not be loaded.')
    await user.click(again)
    await waitFor(() => expect(again).toHaveTextContent('Try again'))
    // The same button all along, so the keyboard keeps its place.
    expect(again).toHaveFocus()
    mend()
    await user.keyboard('{Enter}')
    const tags = await screen.findByRole('button', { name: 'Tags' })
    expect(screen.queryByText('The tags could not be loaded.')).toBeNull()
    await waitFor(() => expect(tags).toHaveFocus())
  })

  it('for the tags when no meeting has one, with the keyboard on what comes after them', async () => {
    const { db, mend, user } = renderApp('#/', '/tags')
    const again = await line('The tags could not be loaded.')
    db.tags = []
    mend()
    await user.click(again)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Settings' })).toHaveFocus())
  })

  it('for the microphones in the settings', async () => {
    const { mend, user } = renderApp('#/settings/recording', '/settings/devices')
    const again = await line('The microphones and other audio devices could not be loaded.')
    mend()
    await user.click(again)
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Microphone' })).toHaveFocus())
    expect(screen.queryByText(/could not be loaded/)).toBeNull()
  })

  it('for the pictures in the notes', async () => {
    const { mend, user } = renderApp('#/meetings/1', '/meetings/1/pictures')
    await openNotes(user)
    const again = await line('The pictures could not be loaded.')
    mend()
    await user.click(again)
    await waitFor(() => expect(screen.queryByText('The pictures could not be loaded.')).toBeNull())
    expect(screen.getByRole('textbox', { name: 'Your notes' })).toHaveFocus()
  })

  it('for a single picture, with another try where it is shown large', async () => {
    const { mend, user } = renderApp('#/meetings/1', '/meetings/1/pictures/:picture')
    await openNotes(user)
    fireEvent.paste(await screen.findByRole('textbox', { name: 'Your notes' }), {
      clipboardData: { types: ['Files'], files: [picture()], getData: () => '' },
    })
    const small = await screen.findByRole('button', { name: 'Picture 1, not loaded, open' })
    expect(small).toHaveTextContent('Not loaded')
    await user.click(small)
    const dialog = screen.getByRole('dialog', { name: 'Picture 1' })
    const again = await within(dialog).findByRole('button', { name: 'Try again' })
    mend()
    await user.click(again)
    expect(await within(dialog).findByRole('img', { name: 'Picture 1' })).toBeInTheDocument()
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Close' })).toHaveFocus())
  })
})

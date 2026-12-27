import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { openNotes } from './openTab'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
})

function renderApp(hash: string) {
  const { server, db } = createMockServer('default')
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

// The first bytes of a PNG file.
const png = () => new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3])], 'shot.png', { type: 'image/png' })
const notes = async (user: ReturnType<typeof userEvent.setup>) => {
  await openNotes(user)
  return screen.findByRole('textbox', { name: 'Your notes' })
}
const paste = (field: HTMLElement, types: string[], files: File[]) =>
  fireEvent.paste(field, { clipboardData: { types, files, getData: () => '' } })

describe('pictures in the notes', () => {
  it('adds a pasted picture, opens it and deletes it', async () => {
    const { db, user } = renderApp('#/meetings/1')
    paste(await notes(user), ['Files'], [png()])

    const list = await screen.findByRole('list', { name: 'Pictures' })
    const thumb = await within(list).findByRole('button', { name: 'Picture 1, open' })
    expect(db.meetings.find((m) => m.id === 1)?.pictures).toHaveLength(1)

    await user.click(thumb)
    const dialog = await screen.findByRole('dialog', { name: 'Picture 1' })
    expect(await within(dialog).findByRole('img', { name: 'Picture 1' })).toHaveAttribute('src', expect.stringMatching(/^data:image\/png;base64,iVBORw0KGgo/))

    await user.click(within(dialog).getByRole('button', { name: 'Delete the picture' }))
    await waitFor(() => expect(screen.queryByRole('list', { name: 'Pictures' })).not.toBeInTheDocument())
    expect(db.meetings.find((m) => m.id === 1)?.pictures).toHaveLength(0)
  })

  it('deletes a picture from its thumbnail', async () => {
    const { db, user } = renderApp('#/meetings/1')
    paste(await notes(user), ['Files'], [png()])
    const list = await screen.findByRole('list', { name: 'Pictures' })
    await user.click(await within(list).findByRole('button', { name: 'Delete picture 1' }))
    await waitFor(() => expect(screen.queryByRole('list', { name: 'Pictures' })).not.toBeInTheDocument())
    expect(db.meetings.find((m) => m.id === 1)?.pictures).toHaveLength(0)
  })

  it('leaves a paste with text to the notes', async () => {
    const { db, user } = renderApp('#/meetings/1')
    const field = await notes(user)
    paste(field, ['Files'], [png()])
    await screen.findByRole('button', { name: 'Picture 1, open' })
    const before = db.meetings.find((m) => m.id === 1)?.pictures?.length

    paste(field, ['text/plain', 'Files'], [png()])
    await new Promise((resolve) => setTimeout(resolve, 300))
    expect(db.meetings.find((m) => m.id === 1)?.pictures).toHaveLength(before ?? 0)
  })

  it('says why a file that is not a picture was refused', async () => {
    const { user } = renderApp('#/meetings/1')
    const notPicture = new File(['<svg/>'], 'drawing.png', { type: 'image/png' })
    paste(await notes(user), ['Files'], [notPicture])
    expect(await screen.findByRole('alert')).toHaveTextContent('Only PNG, JPEG, GIF and WebP pictures can be added.')
  })
})

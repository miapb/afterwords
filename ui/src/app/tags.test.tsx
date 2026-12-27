import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { delay, http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { MOCK_CONNECTION } from '../api/connection'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

const url = (path: string) => `${MOCK_CONNECTION.baseUrl}${path}`

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

function renderApp(hash = '#/settings/tags') {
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
  return { db, server, user: userEvent.setup() }
}

describe('tags in the settings', () => {
  it('puts back the name a tag still has when the new one is refused or empty', async () => {
    const { db, user } = renderApp()
    const [first, second] = [...db.tags].sort((a, b) => a.name.localeCompare(b.name))
    if (!first || !second) throw new Error('tags not found')
    const kept = first.name
    const field = await screen.findByRole('textbox', { name: `Name of tag ${kept}` })
    await user.clear(field)
    await user.type(field, `${second.name}{Enter}`)
    expect(await screen.findByText(/^Not saved: a tag with that name exists already/i)).toBeInTheDocument()
    expect(field).toHaveValue(kept)

    await user.clear(field)
    await user.tab()
    expect(field).toHaveValue(kept)

    await user.clear(field)
    await user.type(field, 'Quarterly{Enter}')
    await waitFor(() => expect(db.tags.find((t) => t.id === first.id)?.name).toBe('Quarterly'))
    expect(await screen.findByRole('textbox', { name: 'Name of tag Quarterly' })).toHaveValue('Quarterly')
    expect(screen.queryByText(/^Not saved/)).not.toBeInTheDocument()
  })

  it('says in the question why a tag was not deleted, and asks once at a time', async () => {
    const { db, server, user } = renderApp()
    let asked = 0
    server.use(
      http.delete(url('/tags/:id'), async () => {
        asked += 1
        await delay(50)
        return HttpResponse.json({ detail: 'disk full' }, { status: 503 })
      }),
    )
    const name = db.tags[0]?.name ?? ''
    await user.click(await screen.findByRole('button', { name: `Delete the tag ${name}` }))
    const dialog = await screen.findByRole('dialog', { name: `Delete the tag “${name}”?` })
    const confirm = within(dialog).getByRole('button', { name: 'Delete tag' })
    await user.click(confirm)
    expect(confirm).toBeDisabled()
    await user.click(confirm)
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Not deleted: Disk full.')
    expect(asked).toBe(1)

    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await user.click(screen.getByRole('button', { name: `Delete the tag ${name}` }))
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument()
  })
})

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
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

function renderApp(hash: string, start: (db: MockDb) => void = () => undefined) {
  const { server, db } = createMockServer('default')
  start(db)
  const writes: string[] = []
  server.events.on('request:start', ({ request }) => {
    if (request.method === 'PATCH' || request.method === 'PUT') writes.push(new URL(request.url).pathname)
  })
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
  return { db, writes, user: userEvent.setup() }
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 300))

describe('a name saved with Enter', () => {
  const tag = (db: MockDb) => db.tags.find((t) => t.name === 'Planning')
  it.each([
    ['a tag', '#/settings/tags', 'Name of tag Planning', tag],
    ['a series', '#/settings/series', 'Name of series Board', (db: MockDb) => db.series.find((s) => s.id === 91)],
    ['a meeting type', '#/settings/types', 'Name', (db: MockDb) => db.templates.find((t) => t.own)],
  ])('keeps the keyboard in the field of %s, and is saved once', async (_, page, label, find) => {
    const { db, writes, user } = renderApp(page, (d) => {
      d.series.push({ id: 91, name: 'Board', kind: 'other' })
      const type = d.templates.find((t) => t.kind === 'summary')
      if (type) d.templates.push({ ...type, id: 900, name: 'Own', label: 'Own', own: true })
    })
    if (label === 'Name') await user.selectOptions(await screen.findByRole('combobox', { name: 'Meeting type' }), 'Own')
    const field = await screen.findByRole('textbox', { name: label })
    const id = find(db)?.id
    await user.clear(field)
    // Left at once, before the service has answered.
    await user.type(field, 'Zebra{Enter}')
    expect(field).toHaveFocus()
    await user.tab()
    await settle()
    expect([...db.tags, ...db.series, ...db.templates].filter((x) => x.name === 'Zebra')).toMatchObject([{ id }])
    expect(writes).toHaveLength(1)
    expect(field).toHaveValue('Zebra')

    // The list has another order now; the keyboard stays with the name.
    await user.clear(field)
    await user.type(field, 'Alpha{Enter}')
    await settle()
    expect(field).toHaveFocus()
    expect(field).toHaveValue('Alpha')
    expect(writes).toHaveLength(2)
  })

  it('shows the name each tag still has when names are refused one right after the other', async () => {
    const { db, user } = renderApp('#/settings/tags')
    const [a, b, taken] = await screen.findAllByRole('textbox', { name: /^Name of tag/ })
    if (!(a instanceof HTMLInputElement) || !(b instanceof HTMLInputElement) || !(taken instanceof HTMLInputElement)) throw new Error('no tags')
    const names = [a.value, b.value]
    const refused = taken.value
    fireEvent.change(a, { target: { value: refused } })
    fireEvent.change(b, { target: { value: refused } })
    fireEvent.keyDown(a, { key: 'Enter' })
    fireEvent.keyDown(b, { key: 'Enter' })
    await waitFor(() => expect([a.value, b.value]).toEqual(names))

    // The first name is taken, the second one refused: the field goes back to the first.
    await user.clear(a)
    await user.type(a, 'Alpha{Enter}')
    fireEvent.change(a, { target: { value: refused } })
    fireEvent.keyDown(a, { key: 'Enter' })
    await waitFor(() => expect(a).toHaveValue('Alpha'))
    await user.tab()
    await settle()
    expect(db.tags.filter((t) => t.name === 'Alpha')).toHaveLength(1)
  })

  it('keeps the keyboard in the person of an action item, closes the list of names, and is saved once', async () => {
    const { db, writes, user } = renderApp('#/action-items')
    const item = db.actionItems.find((i) => !i.done && i.owner === 'me')
    if (!item) throw new Error('no item')
    const field = await screen.findByRole('combobox', { name: `Person for: ${item.task}` })
    await user.clear(field)
    await user.type(field, 'Speaker 9{Enter}')
    expect(field).toHaveFocus()
    expect(field).toHaveAttribute('aria-expanded', 'false')
    await user.tab()
    await waitFor(() => expect(db.actionItems.find((i) => i.id === item.id)?.owner).toBe('Speaker 9'))
    await settle()
    expect(writes).toHaveLength(1)
    expect(field).toHaveValue('Speaker 9')
  })

  it('goes on to the list when another person takes the action item out of it', async () => {
    const { db, user } = renderApp('#/action-items')
    const item = db.actionItems.find((i) => !i.done && i.owner === 'me')
    if (!item) throw new Error('no item')
    await screen.findByRole('combobox', { name: `Person for: ${item.task}` })
    await user.selectOptions(screen.getByRole('combobox', { name: 'Owner' }), 'me')
    const field = screen.getByRole('combobox', { name: `Person for: ${item.task}` })
    await user.clear(field)
    await user.type(field, 'Speaker 9{Enter}')
    await waitFor(() => expect(field).not.toBeInTheDocument())
    await waitFor(() => expect(document.body).not.toHaveFocus())
  })
})

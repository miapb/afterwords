import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { MOCK_CONNECTION } from '../api/connection'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { openParticipants } from './openTab'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

function renderApp(hash: string, prepare?: (db: ReturnType<typeof createMockServer>['db']) => void) {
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

const ASK = 'Ask the support team which exports customers use most'
const person = (task: string) => screen.findByRole('combobox', { name: `Person for: ${task}` })

describe('speaker names', () => {
  it('shows a name given to a speaker on the action items at once, also when two are made one', async () => {
    const { user } = renderApp('#/meetings/1')
    await user.click(await screen.findByRole('tab', { name: /^Action items/ }))
    expect(await person(ASK)).toHaveValue('Speaker 1')

    await user.click(screen.getByRole('button', { name: /^Participants: / }))
    const dialog = screen.getByRole('dialog', { name: 'Participants' })
    const name = async (label: string, value: string) => {
      const field = within(dialog).getByRole('textbox', { name: `Name of ${label}` })
      await user.clear(field)
      await user.type(field, `${value}{Enter}`)
    }
    await name('Speaker 1', 'Kari')
    await waitFor(async () => expect(await person(ASK)).toHaveValue('Kari'))
    await name('Speaker 2', 'Kari')
    await waitFor(async () => expect(await person('Update the release page with the new scope')).toHaveValue('Kari'))
    expect(within(dialog).queryByText(/no longer in the list/)).not.toBeInTheDocument()
  })

  it('keeps the order of the list while it is open, so Tab goes on to the next person', async () => {
    const { user } = renderApp('#/meetings/1')
    const list = await openParticipants(user)
    const names = () => list.getAllByRole('textbox', { name: /^Name of / }).map((f) => f.getAttribute('aria-label'))
    const before = names()
    expect(before.indexOf('Name of Speaker 1')).toBeLessThan(before.indexOf('Name of Speaker 2'))
    const field = list.getByRole('textbox', { name: 'Name of Speaker 1' })
    await user.clear(field)
    await user.type(field, 'Vera{Enter}')
    expect(await screen.findByRole('button', { name: /^Participants: .*Vera/ })).toBeInTheDocument()
    expect(names()).toEqual(before)

    // Also of those who came while it was open.
    for (const name of ['Xaver', 'Yrsa']) {
      await user.type(list.getByRole('textbox', { name: 'Add a participant' }), `${name}{Enter}`)
      await list.findByDisplayValue(name)
    }
    const added = names()
    const xaver = list.getByDisplayValue('Xaver')
    await user.clear(xaver)
    await user.type(xaver, 'Zoe{Enter}')
    expect(await screen.findByRole('button', { name: /^Participants: .*Zoe/ })).toBeInTheDocument()
    expect(names()).toEqual(added)

    // Sorted by name the next time.
    await user.click(screen.getByRole('button', { name: /^Participants: / }))
    await user.click(screen.getByRole('button', { name: /^Participants: / }))
    const after = within(screen.getByRole('dialog', { name: 'Participants' })).getAllByRole('textbox', { name: /^Name of / })
    expect(after.at(-1)).toHaveValue('Zoe')
  })

  it('has the people under the title only, and starts the transcript with what was said', async () => {
    renderApp('#/meetings/1')
    const drawer = within(await screen.findByRole('complementary', { name: 'Transcript' }))
    expect(await drawer.findAllByRole('listitem')).not.toHaveLength(0)
    expect(drawer.queryByRole('textbox')).not.toBeInTheDocument()
    expect(drawer.queryByText('Participants')).not.toBeInTheDocument()
    expect(drawer.queryByRole('button', { name: /label/i })).not.toBeInTheDocument()
  })

  it('saves a name typed under Participants when the list is closed by a click outside it', async () => {
    const { user, db } = renderApp('#/meetings/1')
    const speaker = () => db.meetings.find((m) => m.id === 1)?.speakers.find((s) => s.label === 'Speaker 1')
    await user.click(await screen.findByRole('button', { name: /^Participants: / }))
    const field = within(screen.getByRole('dialog', { name: 'Participants' })).getByRole('textbox', { name: 'Name of Speaker 1' })
    await user.clear(field)
    await user.type(field, 'Kari')
    await user.click(screen.getByRole('tab', { name: /^Decisions/ }))
    expect(screen.queryByRole('dialog', { name: 'Participants' })).not.toBeInTheDocument()
    await waitFor(() => expect(speaker()?.display_name).toBe('Kari'))
    expect(await screen.findByRole('button', { name: /^Participants: .*Kari/ })).toBeInTheDocument()
  })

  describe('changed again before the page has the new list', () => {
    async function openWithSlowList() {
      const { user, db, server } = renderApp('#/meetings/1')
      const saved = () => db.meetings.find((m) => m.id === 1)?.speakers.find((s) => s.label === 'Speaker 1')?.display_name
      await user.click(await screen.findByRole('button', { name: /^Participants: / }))
      const field = () => within(screen.getByRole('dialog', { name: 'Participants' })).getByRole('textbox', { name: 'Name of Speaker 1' })
      let send: () => void = () => undefined
      const sent = new Promise<void>((resolve) => (send = resolve))
      // Without an answer of its own, the usual one follows.
      server.use(http.get(`${MOCK_CONNECTION.baseUrl}/meetings/1`, () => sent))
      await user.clear(field())
      await user.type(field(), 'Kar{Enter}')
      await waitFor(() => expect(saved()).toBe('Kar'))
      expect(screen.queryByRole('button', { name: /^Participants: .*Kar/ })).not.toBeInTheDocument()
      return { user, saved, field, send }
    }

    it('saves that a name was taken away', async () => {
      const { user, saved, field, send } = await openWithSlowList()
      await user.clear(field())
      await user.keyboard('{Enter}')
      await waitFor(() => expect(saved()).toBeNull())
      send()
      await waitFor(() => expect(field()).toHaveValue('Speaker 1'))
    })

    it('keeps what is being typed when the list comes in', async () => {
      const { user, saved, field, send } = await openWithSlowList()
      await user.type(field(), 'i')
      send()
      expect(await screen.findByRole('button', { name: /^Participants: .*Kar/ })).toBeInTheDocument()
      expect(field()).toHaveValue('Kari')
      expect(field()).toHaveFocus()
      await user.keyboard('{Enter}')
      await waitFor(() => expect(saved()).toBe('Kari'))
      expect(await screen.findByRole('button', { name: /^Participants: .*Kari/ })).toBeInTheDocument()
    })
  })

  describe('given twice in a row, with a slow service', () => {
    /** Types two names. Each reaches the service when it is let through. */
    async function typeTwo(first: string, second: string) {
      const { user, db, server } = renderApp('#/meetings/1')
      const saved = () => db.meetings.find((m) => m.id === 1)?.speakers.find((s) => s.label === 'Speaker 1')?.display_name
      const waiting: (() => void)[] = []
      server.use(http.put(`${MOCK_CONNECTION.baseUrl}/meetings/1/speakers/:label`, () => new Promise<void>((resolve) => waiting.push(resolve))))
      await user.click(await screen.findByRole('button', { name: /^Participants: / }))
      const field = within(screen.getByRole('dialog', { name: 'Participants' })).getByRole('textbox', { name: 'Name of Speaker 1' })
      const type = async (name: string) => {
        await user.clear(field)
        await user.type(field, `${name}{Enter}`)
      }
      await type(first)
      await type(second)
      const letThrough = async () => {
        await waitFor(() => expect(waiting).not.toHaveLength(0))
        waiting.shift()?.()
      }
      return { saved, field, type, letThrough, waiting }
    }
    const inTheList = (name: string) => screen.findByRole('button', { name: new RegExp(`^Participants: .*${name}(,|$)`) })

    it('saves them in the order they were typed', async () => {
      const { saved, field, letThrough, waiting } = await typeTwo('Kar', 'Kari')
      await new Promise((resolve) => setTimeout(resolve, 200))
      expect(waiting).toHaveLength(1)
      await letThrough()
      await letThrough()
      await waitFor(() => expect(saved()).toBe('Kari'))
      expect(await inTheList('Kari')).toBeInTheDocument()
      expect(field).toHaveValue('Kari')
    })

    it('goes on showing the second when the list with the first comes in', async () => {
      const { saved, field, type, letThrough } = await typeTwo('Kar', 'Kari')
      await letThrough()
      expect(await inTheList('Kar')).toBeInTheDocument()
      expect(field).toHaveValue('Kari')
      // Back to the first one, which is what the list says at the moment.
      await type('Kar')
      await letThrough()
      await waitFor(() => expect(saved()).toBe('Kari'))
      await letThrough()
      await waitFor(() => expect(saved()).toBe('Kar'))
      expect(field).toHaveValue('Kar')
    })
  })

  it('can save the same name once more after an error', async () => {
    const { user, db, server } = renderApp('#/meetings/1')
    server.use(
      http.put(`${MOCK_CONNECTION.baseUrl}/meetings/1/speakers/:label`, () => HttpResponse.json({ detail: 'disk full' }, { status: 500 }), { once: true }),
    )
    await user.click(await screen.findByRole('button', { name: /^Participants: / }))
    const dialog = within(screen.getByRole('dialog', { name: 'Participants' }))
    const field = dialog.getByRole('textbox', { name: 'Name of Speaker 1' })
    await user.clear(field)
    await user.type(field, 'Kari{Enter}')
    expect(await dialog.findByRole('alert')).toHaveTextContent('Disk full.')
    expect(field).toHaveValue('Kari')
    await user.click(field)
    await user.keyboard('{Enter}')
    await waitFor(() => expect(db.meetings.find((m) => m.id === 1)?.speakers.find((s) => s.label === 'Speaker 1')?.display_name).toBe('Kari'))
  })

  it('lists everyone in the meeting for an item, whoever has it now', async () => {
    const { user, db } = renderApp('#/meetings/1', (d) => {
      const speakers = d.meetings.find((m) => m.id === 1)?.speakers ?? []
      for (const s of speakers) s.display_name = { me: 'Mia', 'Speaker 1': 'Kari', 'Speaker 2': 'Ola' }[s.label] ?? null
    })
    await user.click(await screen.findByRole('tab', { name: /^Action items/ }))
    const field = await person(ASK)
    await waitFor(() => expect(field).toHaveValue('Kari'))
    await user.click(field)
    const options = () => screen.getAllByRole('option').map((o) => o.textContent)
    expect(options()).toEqual(['Mia', 'Kari', 'Ola'])
    // Typing narrows the list, and Escape puts the name back.
    await user.clear(field)
    await user.type(field, 'ol')
    expect(options()).toEqual(['Ola'])
    await user.keyboard('{Escape}')
    expect(field).toHaveValue('Kari')
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()

    await user.keyboard('{ArrowUp}{Enter}')
    await waitFor(() => expect(db.actionItems.find((i) => i.task === ASK)?.owner).toBe('Ola'))
    await user.click(field)
    await user.click(screen.getByRole('option', { name: 'Mia' }))
    await waitFor(() => expect(db.actionItems.find((i) => i.task === ASK)?.owner).toBe('Mia'))
  })

  it('asks who a label was that is no longer in the meeting, and the answer can be changed', async () => {
    const { user } = renderApp('#/meetings/1', (d) => {
      const meeting = d.meetings.find((m) => m.id === 1)
      const item = d.actionItems.find((i) => i.task === ASK)
      if (item) item.owner = 'Speaker 9'
      for (const s of meeting?.speakers ?? []) if (s.label === 'Speaker 1') s.display_name = 'Kari'
    })
    await user.click(await screen.findByRole('tab', { name: /^Action items/ }))
    expect(await person(ASK)).toHaveValue('Speaker 9')
    await user.click(screen.getByRole('button', { name: /^Participants: / }))
    const who = screen.getByRole('combobox', { name: 'Who was Speaker 9?' })
    await user.selectOptions(who, 'Kari')
    await waitFor(async () => expect(await person(ASK)).toHaveValue('Kari'))
    await waitFor(() => expect(who).toBeEnabled())
    await user.selectOptions(who, 'Speaker 2')
    await waitFor(async () => expect(await person(ASK)).toHaveValue('Speaker 2'))
  })
})

describe('the Code tab', () => {
  it('is off until it is turned on under Advanced in the settings', async () => {
    const { user, db } = renderApp('#/settings/code')
    const advanced = await screen.findByRole('group', { name: 'Advanced' })
    expect(within(advanced).getByRole('button', { name: 'Code' })).toBeInTheDocument()
    const show = await screen.findByRole('checkbox', { name: 'Show the Code tab on meetings' })
    expect(show).not.toBeChecked()
    expect(db.repos.length).toBeGreaterThan(0)
    window.location.hash = '#/meetings/1'
    expect(await screen.findByRole('tab', { name: /^Decisions/ })).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Code' })).not.toBeInTheDocument()

    window.location.hash = '#/settings/code'
    await user.click(await screen.findByRole('checkbox', { name: 'Show the Code tab on meetings' }))
    await waitFor(() => expect(db.settings.code_tab).toBe(true))
    window.location.hash = '#/meetings/1'
    expect(await screen.findByRole('tab', { name: 'Code' })).toBeInTheDocument()
  })
})

import { render, screen, waitFor, within } from '@testing-library/react'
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

const typeId = (db: ReturnType<typeof renderApp>['db'], label: string) => db.templates.find((t) => t.label === label)?.id

describe('meeting types', () => {
  it('records as a type, or as the next meeting of a series, which brings its type', async () => {
    const { db, user } = renderApp('#/', 'standup')
    await user.click(await screen.findByRole('button', { name: 'More ways to start' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Retro' }))
    expect(await screen.findByRole('button', { name: 'Type: Retro' })).toBeInTheDocument()
    expect(db.meetings.at(-1)).toMatchObject({ status: 'recording', type_id: typeId(db, 'Retro'), series_id: null })
  })

  it('records the next meeting of a series', async () => {
    const { db, user } = renderApp('#/', 'standup')
    await user.click(await screen.findByRole('button', { name: 'More ways to start' }))
    await user.click(await screen.findByRole('menuitem', { name: /^Team standup/ }))
    expect(await screen.findByRole('button', { name: 'Type: Standup' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Series: Team standup' })).toBeInTheDocument()
    expect(db.meetings.at(-1)).toMatchObject({ type_id: null, series_id: 90 })
  })

  it('shows the three series used last when there are many, and all of them by name', async () => {
    const { user } = renderApp('#/', 'manyseries')
    await user.click(await screen.findByRole('button', { name: 'More ways to start' }))
    const names = () => {
      const all = screen.getAllByRole('menuitem').map((item) => item.textContent)
      return all.slice(0, all.indexOf('General'))
    }
    await waitFor(() => expect(names()).toHaveLength(4))
    expect(names().slice(0, 3).sort()).toEqual(['Design review', 'Release planning', 'Vendor follow-up'])
    await user.click(screen.getByRole('menuitem', { name: 'All 11 series…' }))
    expect(names()).toHaveLength(11)
    expect(names()).toEqual([...names()].sort())
    // Closed and opened again, it is short once more.
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'More ways to start' }))
    expect(names()).toHaveLength(4)
  })

  it('has the choices of a meeting in groups', async () => {
    const { user } = renderApp('#/meetings/1')
    await user.click(await screen.findByRole('button', { name: 'More actions' }))
    const groups = within(screen.getByRole('menu', { name: 'More actions' })).getAllByRole('group')
    expect(groups.map((g) => g.getAttribute('aria-label'))).toEqual(['Share', 'Change', 'Put away'])
    const first = (g: HTMLElement | undefined) => g && within(g).getAllByRole('menuitem').map((i) => i.textContent)
    expect(first(groups[0])).toEqual(expect.arrayContaining(['Copy']))
    expect(first(groups[2])).toEqual(expect.arrayContaining(['Archive', 'Delete']))
  })

  it('lists the types by name, after General', async () => {
    const { user } = renderApp('#/')
    await user.click(await screen.findByRole('button', { name: 'More ways to start' }))
    const all = screen.getAllByRole('menuitem').map((item) => item.textContent)
    const types = all.slice(all.indexOf('General'), all.indexOf('Notes without a recording'))
    expect(types.length).toBeGreaterThan(3)
    expect(types.slice(1)).toEqual(types.slice(1).sort((a, b) => a.localeCompare(b)))
  })

  it('offers to redo a summary written as another type', async () => {
    const { db, user } = renderApp('#/meetings/1')
    await user.click(await screen.findByRole('button', { name: 'Type: General' }))
    await user.click(screen.getByRole('menuitemradio', { name: 'Customer meeting' }))
    const redo = await screen.findByRole('button', { name: 'Redo as Customer meeting' })
    expect(screen.getByText('This summary was written as General.')).toBeInTheDocument()
    await user.click(redo)
    await waitFor(() => expect(db.jobs.at(-1)).toMatchObject({ kind: 'redo', meeting_id: 1 }))
    await waitFor(() => expect(screen.queryByText('This summary was written as General.')).not.toBeInTheDocument())
  })

  it('lets the series remember the type of a meeting', async () => {
    const { db, user } = renderApp('#/meetings/1', 'standup')
    await user.click(await screen.findByRole('button', { name: 'Type: General' }))
    await user.click(screen.getByRole('menuitem', { name: /^Use General for Team standup from now on/ }))
    await waitFor(() => expect(db.series[0]).toMatchObject({ type_id: 1, kind: 'other' }))
  })

  it('picks another type in the redo form', async () => {
    const { db, user } = renderApp('#/meetings/1')
    await screen.findByRole('button', { name: 'Type: General' })
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Redo summary' }))
    const form = await screen.findByRole('dialog', { name: 'Redo the summary' })
    await user.selectOptions(within(form).getByRole('combobox', { name: 'Meeting type' }), 'Retro')
    await user.click(within(form).getByRole('button', { name: 'Redo' }))
    await waitFor(() => expect(db.meetings.find((m) => m.id === 1)?.type_id).toBe(typeId(db, 'Retro')))
  })

  it('adds, renames and deletes a type of your own', async () => {
    const { db, user } = renderApp('#/settings/types')
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Meeting type' }), 'Retro')
    expect(screen.queryByRole('button', { name: /^Delete the type/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'New type' }))
    const name = screen.getByRole('textbox', { name: 'Name of the new type' })
    await user.type(name, 'retro{Enter}')
    expect(await screen.findByText(/a meeting type with that name exists already/i)).toBeInTheDocument()
    await user.clear(name)
    await user.type(name, 'Board{Enter}')
    const field = await screen.findByRole('textbox', { name: 'Name' })
    expect(db.templates.at(-1)).toMatchObject({ label: 'Board', own: true, prompt: db.templates.find((t) => t.label === 'Retro')?.prompt })

    await user.clear(field)
    await user.type(field, 'Board meeting{Enter}')
    await waitFor(() => expect(db.templates.at(-1)?.label).toBe('Board meeting'))
    const text = screen.getByRole('textbox', { name: /^Instructions/ })
    await user.clear(text)
    await user.type(text, 'Only the decisions, please.')
    expect(screen.getByText(/There is no section called Action items here/)).toBeInTheDocument()
    for (const sections of ['Beslutninger og oppgaver', 'Beslut, åtgärder', 'Beslutninger, opgaver', 'Beschlüsse, Aufgaben', 'Avgjersler, oppgåver', 'Beslut, handlingar', 'Beslutninger, handlinger', 'Décisions, actions', 'Décisions et points d’action', 'Décisions, tâches', 'Besluiten en actiepunten', 'Beslissingen, taken']) {
      await user.clear(text)
      await user.type(text, sections)
      expect(screen.queryByText(/There is no section called/)).not.toBeInTheDocument()
    }
    await user.clear(text)
    await user.type(text, 'The decisions that were taken, and what actions they lead to.')
    expect(screen.getByText(/There is no section called Action items here/)).toBeInTheDocument()

    await user.click(await screen.findByRole('button', { name: 'Delete the type Board meeting' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete type' }))
    await waitFor(() => expect(db.templates.some((t) => t.own)).toBe(false))
    expect(await screen.findByRole('combobox', { name: 'Meeting type' })).toHaveDisplayValue('General')
  })

  it.each([
    ['/settings/types', /^Instructions/],
    ['/settings/templates', /^Compare and combine notes/],
  ])('says on %s that emptied instructions are not saved', async (page, label) => {
    const { db, user } = renderApp(`#${page}`)
    const text = await screen.findByRole('textbox', { name: label })
    const before = db.templates.map((t) => t.prompt)
    await user.clear(text)
    expect(text).toHaveAccessibleDescription('Empty instructions are not saved. The last saved text is still used.')
    expect(screen.queryByText(/There is no section called/)).not.toBeInTheDocument()
    await user.tab()
    await user.type(text, 'Decisions and action items.')
    // Nothing was sent when the empty field was left.
    expect(db.templates.map((t) => t.prompt)).toEqual(before)
    expect(screen.queryByText(/^Empty instructions/)).not.toBeInTheDocument()
    await user.tab()
    await waitFor(() => expect(db.templates.some((t) => t.prompt === 'Decisions and action items.')).toBe(true))
  })
})

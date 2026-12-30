import { render, screen, waitFor, within } from '@testing-library/react'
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

function renderApp(hash: string, change: (db: MockDb) => void = () => undefined, scenario: 'default' | 'standup' = 'default') {
  const { server, db } = createMockServer(scenario)
  change(db)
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

const speak = (id: number, language: string | null) => (db: MockDb) => {
  const meeting = db.meetings.find((m) => m.id === id)
  if (!meeting) throw new Error(`no meeting ${String(id)}`)
  meeting.language = language
}

/** The language a screen reader takes for it; undefined is the page's own, English. */
const languageOf = (el: Element | null | undefined) => {
  if (!el) throw new Error('nothing to read')
  return el.closest('[lang]:not(html)')?.getAttribute('lang') ?? undefined
}

const TITLE = 'Weekly sync: release planning'
const DECISION = 'The export dialog moves to the next release.'

describe('the language of a meeting for screen readers', () => {
  it("marks the meeting's own text with its language, and not the app's words", async () => {
    const { user, db } = renderApp('#/meetings/1?tab=transcript', speak(1, 'no'))
    const title = await screen.findByRole('button', { name: TITLE })
    expect(languageOf(within(title).getByText(TITLE))).toBe('no')
    // Its tooltip is the app's.
    expect(languageOf(title)).toBeUndefined()

    const summary = await screen.findByRole('region', { name: 'Summary' })
    expect(languageOf(summary.querySelector('li, p'))).toBe('no')
    expect(languageOf(within(summary).getByRole('button', { name: 'Edit the summary' }))).toBeUndefined()

    const drawer = await screen.findByRole('complementary', { name: 'Transcript' })
    await within(drawer).findAllByRole('listitem')
    expect(languageOf(drawer.querySelector('[data-segment]'))).toBe('no')
    expect(languageOf(within(drawer).getByRole('heading', { name: 'Transcript' }))).toBeUndefined()

    const task = db.actionItems.find((i) => i.meeting_id === 1 && !i.done)?.task ?? ''
    await user.click(screen.getByRole('tab', { name: /^Action items/ }))
    expect(languageOf(await screen.findByText(task))).toBe('no')

    await user.click(screen.getByRole('tab', { name: /^Decisions/ }))
    const line = await screen.findByRole('group', { name: DECISION })
    expect(languageOf(within(line).getByText(DECISION))).toBe('no')
    expect(languageOf(within(line).getByRole('button', { name: 'Not a decision' }))).toBeUndefined()
  })

  it('leaves what was written in another language unmarked, but not the transcript', async () => {
    const { user, db } = renderApp('#/meetings/1?tab=transcript', (d) => {
      speak(1, 'no')(d)
      for (const m of d.meetings) if (m.id === 1) m.other_language = true
    })
    const heading = await screen.findByRole('button', { name: TITLE })
    expect(languageOf(within(heading).getByText(TITLE))).toBeUndefined()
    const summary = await screen.findByRole('region', { name: 'Summary' })
    expect(languageOf(summary.querySelector('li, p'))).toBeUndefined()
    const drawer = await screen.findByRole('complementary', { name: 'Transcript' })
    await within(drawer).findAllByRole('listitem')
    expect(languageOf(drawer.querySelector('[data-segment]'))).toBe('no')
    await user.click(screen.getByRole('tab', { name: /^Action items/ }))
    const task = db.actionItems.find((i) => i.meeting_id === 1 && !i.done)?.task ?? ''
    expect(languageOf(await screen.findByText(task))).toBeUndefined()
    await user.click(screen.getByRole('tab', { name: /^Decisions/ }))
    expect(languageOf(within(await screen.findByRole('group', { name: DECISION })).getByText(DECISION))).toBeUndefined()

    // In search, what was said is still in the meeting's language.
    await user.type(screen.getByRole('searchbox'), 'checklist')
    const hits = within(await screen.findByRole('region', { name: TITLE })).getAllByRole('button').slice(1)
    const languages = hits.map((hit) => [hit.textContent.startsWith('Transcript') ? 'said' : 'written', languageOf(hit.querySelector('mark'))])
    expect(languages).toContainEqual(['said', 'no'])
    expect(languages).not.toContainEqual(['written', 'no'])
  })

  it('does not guess while the language is not known', async () => {
    renderApp('#/meetings/1?tab=transcript', (db) => {
      for (const m of db.meetings) m.language = null
    })
    await screen.findByRole('button', { name: TITLE })
    const drawer = await screen.findByRole('complementary', { name: 'Transcript' })
    await within(drawer).findAllByRole('listitem')
    expect(document.querySelectorAll('body [lang]')).toHaveLength(0)
  })

  it('gives each action item the language of its own meeting', async () => {
    const { db, user } = renderApp('#/action-items', (d) => {
      speak(1, 'no')(d)
      for (const m of d.meetings) if (m.id !== 1) m.language = 'de'
    })
    await screen.findByRole('heading', { name: 'Action items', level: 1 })
    const mine = db.actionItems.find((i) => i.meeting_id === 1 && !i.done)
    const other = db.actionItems.find((i) => i.meeting_id !== 1 && !i.done)
    expect(languageOf(await screen.findByText(mine?.task ?? ''))).toBe('no')
    expect(languageOf(screen.getByText(other?.task ?? ''))).toBe('de')
    expect(languageOf(screen.getAllByText(TITLE).find((el) => el.closest('a')))).toBe('no')

    // Also as the list to select several from.
    const more = screen.getAllByRole('button', { name: /^More: / })[0]
    if (!more) throw new Error('no menu')
    await user.click(more)
    await user.click(screen.getByRole('menuitem', { name: /^Select/ }))
    expect(languageOf(screen.getByText(mine?.task ?? ''))).toBe('no')
    expect(languageOf(screen.getByRole('checkbox', { name: `Select: ${String(mine?.task)}` }))).toBeUndefined()
  })

  it('gives each search result the language of its own meeting', async () => {
    const { user } = renderApp('#/meetings/1', speak(1, 'no'))
    await user.type(await screen.findByRole('searchbox'), 'checklist')
    const result = await screen.findByRole('region', { name: TITLE })
    const [heading, hit] = within(result).getAllByRole('button')
    if (!heading) throw new Error('no result')
    expect(languageOf(within(heading).getByText(TITLE))).toBe('no')
    expect(languageOf(hit?.querySelector('mark'))).toBe('no')
    expect(languageOf(hit)).toBeUndefined()
  })

  it('marks the front page and the standup log too', async () => {
    const { user } = renderApp('#/standups', (d) => {
      for (const m of d.meetings) m.language = 'no'
    }, 'standup')
    const entry = (await screen.findAllByRole('listitem')).find((li) => li.querySelector('[data-part]') && !li.querySelector('li'))
    expect(languageOf(entry?.querySelector('p > span'))).toBe('no')
    expect(languageOf(entry?.querySelector('[data-part]'))).toBeUndefined()
    window.location.hash = '#/'
    // The earlier ones are there while the side menu is away.
    await user.click(screen.getByRole('button', { name: 'Hide the side menu' }))
    const earlier = await screen.findByRole('region', { name: 'Earlier meetings' })
    expect(within(earlier).getAllByRole('link').every((a) => a.querySelector('[lang="no"]'))).toBe(true)
  })

  it('marks the title of the latest meeting and what it was about', async () => {
    renderApp('#/', (d) => {
      speak(1, 'no')(d)
      d.meetings = d.meetings.filter((m) => m.id === 1)
    })
    const latest = await screen.findByRole('link', { name: /Open meeting$/ })
    await waitFor(() => expect(latest.querySelectorAll('[lang="no"]')).toHaveLength(2))
    expect(languageOf(within(latest).getByText(TITLE))).toBe('no')
    expect(languageOf(within(latest).getByText('Latest meeting'))).toBeUndefined()
  })

  it('leaves them unmarked when the summary was asked for in another language', async () => {
    renderApp('#/', (d) => {
      speak(1, 'no')(d)
      d.meetings = d.meetings.filter((m) => m.id === 1)
      for (const m of d.meetings) m.other_language = true
    })
    const latest = await screen.findByRole('link', { name: /Open meeting$/ })
    await waitFor(() => expect(latest).toHaveTextContent(/planning.{40,}Open meeting$/))
    expect(latest.querySelectorAll('[lang]')).toHaveLength(0)
  })
})

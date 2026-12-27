import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { SEARCH_DEBOUNCE_MS } from '../lib/search'
import type { Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { pickShown } from './openTab'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  vi.restoreAllMocks()
  window.location.hash = ''
  localStorage.clear()
})

function renderApp(hash = '#/', scenario: Scenario = 'default') {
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

const searchBox = () => screen.getByRole('searchbox', { name: 'Search meetings' })
const findResults = () => screen.findByRole('region', { name: 'Search' })

describe('search', () => {
  it('has its field on the page, beside the side menu', async () => {
    renderApp('#/meetings/1')
    await screen.findByRole('heading', { level: 1 })
    expect(within(screen.getByRole('main')).getByRole('searchbox', { name: 'Search meetings' })).toBeInTheDocument()
    expect(within(screen.getByRole('navigation', { name: 'Meetings and settings' })).queryByRole('searchbox')).not.toBeInTheDocument()
  })

  it('replaces the list with results grouped by meeting, with the matches marked', async () => {
    const { user } = renderApp()
    await screen.findAllByText('Weekly sync: release planning')
    await user.type(searchBox(), 'migrat')
    const list = await within(await findResults()).findByRole('list', { name: 'Search results' })
    expect(screen.queryByRole('region', { name: 'All meetings' })).not.toBeInTheDocument()
    expect(within(await findResults()).getByText('1 meeting')).toBeInTheDocument()
    const group = within(list).getByRole('region', { name: 'Weekly sync: release planning' })
    expect(within(group).getAllByRole('button')).toHaveLength(5)
    expect(within(group).getByText('Summary')).toBeInTheDocument()
    expect(within(group).getAllByText('Transcript')).toHaveLength(3)
    expect(group.querySelectorAll('mark')[0]?.textContent).toMatch(/^migrat/i)
    expect(window.location.hash).toBe('#/?q=migrat')
  })

  it('opens a transcript hit in the transcript drawer with the line marked', async () => {
    const { user, db } = renderApp('#/?q=checklist')
    const group = await screen.findByRole('region', { name: 'Weekly sync: release planning' })
    const transcriptHit = within(group)
      .getAllByRole('button')
      .find((b) => b.textContent.startsWith('Transcript'))
    if (!transcriptHit) throw new Error('no transcript hit')
    await user.click(transcriptHit)

    const line = db.meetings[0]?.segments.find((s) => s.text.includes('checklist'))
    expect(window.location.hash).toBe(`#/meetings/1?q=checklist&tab=transcript&line=${String(line?.id)}`)
    const drawer = await screen.findByRole('complementary', { name: 'Transcript' })
    const marked = await waitFor(() => {
      const el = drawer.querySelector('li[aria-current="true"]')
      if (!el) throw new Error('no marked line')
      return el
    })
    expect(marked.textContent).toContain('migration checklist by Thursday')
    expect(marked.querySelector('mark')?.textContent).toBe('checklist')
    expect(transcriptHit).toHaveAttribute('aria-current', 'true')
  })

  it('finds a meeting by its title, its series and its tags, and marks why', async () => {
    const { user, db } = renderApp()
    const meeting = db.meetings.find((m) => m.title === 'Vendor demo: document search')
    if (!meeting) throw new Error('no meeting')
    db.series.push({ id: 90, name: 'Harbour club', kind: 'other' })
    db.tags.push(...['Apples', 'Bread', 'Quarterly'].map((name, i) => ({ id: 901 + i, name, color: null })))
    Object.assign(meeting, { series_id: 90, tagIds: [901, 902, 903] })
    const found = async (query: string) => {
      await user.clear(searchBox())
      await user.type(searchBox(), query)
      await waitFor(() => expect(window.location.hash).toContain(new URLSearchParams({ q: query }).toString()))
      const group = await screen.findByRole('region', { name: /^Vendor\s*demo: document search$/ })
      return { group, marked: () => [...group.querySelectorAll('mark')].map((m) => m.textContent) }
    }
    const bySeries = await found('harbour vend')
    await waitFor(() => expect(bySeries.marked()).toEqual(['Vendor', 'Harbour']))
    expect(within(bySeries.group).getByText('Series:', { exact: false })).toHaveTextContent('Series: Harbour club')
    const byTag = await found('quarter')
    await waitFor(() => expect(byTag.marked()).toEqual(['Quarterly']))
    // The tag that matches is never one of those only counted.
    expect(byTag.group).toHaveTextContent('Quarterly, Apples +1')
    expect(byTag.group).not.toHaveTextContent('Series:')
    await user.click(within(byTag.group).getByRole('button'))
    expect(window.location.hash).toBe('#/meetings/3?q=quarter')
    // Words in two tags are not a phrase: only the note has it.
    meeting.note = 'Apples bread'
    const byText = await found('"apples bread"')
    await waitFor(() => expect(byText.marked()).toEqual(['Apples', 'bread']))
    expect(byText.group).toHaveTextContent('Apples, Bread +1')
  })

  it('opens a note hit at your notes', async () => {
    const { user } = renderApp('#/?q=dry%20run')
    const group = await screen.findByRole('region', { name: 'Weekly sync: release planning' })
    await user.click(within(group).getByRole('button', { name: /Your notes/ }))
    await waitFor(() => expect(window.location.hash).toMatch(/^#\/meetings\/1\?q=dry\+run&tab=notes/))
    expect(await screen.findByRole('textbox', { name: 'Your notes' })).toBeInTheDocument()
  })

  it('matches Norwegian letters exactly and ignores case', async () => {
    const { user } = renderApp()
    await user.type(searchBox(), 'PÅKREV')
    await within(await findResults()).findByRole('region', { name: 'Arkitekturmøte: datamodell for tagger' })
    await user.clear(searchBox())
    await user.type(searchBox(), 'pakrev')
    expect(await within(await findResults()).findByText('No meetings match “pakrev”.')).toBeInTheDocument()
  })

  it('searches only the archived meetings when they are shown', async () => {
    const { user } = renderApp('#/?q=migration')
    await screen.findByRole('region', { name: 'Weekly sync: release planning' })
    await pickShown(user, 'Archived')
    expect(await within(await findResults()).findByText('No meetings in the archive match “migration”.')).toBeInTheDocument()
  })

  it('searches the archive too after “Search all meetings”', async () => {
    const { user, db } = renderApp('#/')
    const old = db.meetings.find((m) => m.title === 'Weekly sync: release planning')
    if (!old) throw new Error('no meeting')
    old.archived_at = '2026-12-01T09:00:00Z'
    await user.click(await screen.findByRole('button', { name: /^Architecture \d/ }))
    await user.type(searchBox(), 'migration')
    await user.click(await within(await findResults()).findByRole('button', { name: 'Search all meetings' }))
    expect(await screen.findByRole('region', { name: 'Weekly sync: release planning' })).toHaveTextContent('Archived')
  })

  it('offers all meetings under the hits of a tag, as the one way to search wider', async () => {
    const { user } = renderApp()
    await user.click(await screen.findByRole('button', { name: /^Planning \d/ }))
    await user.type(searchBox(), 'the')
    const all = await within(await findResults()).findByRole('button', { name: 'Search all meetings' })
    const inTag = screen.getByRole('list', { name: 'Search results' }).children.length
    expect(screen.queryByRole('button', { name: 'Also search archived meetings' })).not.toBeInTheDocument()
    await user.click(all)
    await waitFor(() => expect(screen.getByRole('list', { name: 'Search results' }).children.length).toBeGreaterThan(inTag))
    expect(screen.queryByRole('button', { name: 'Search all meetings' })).not.toBeInTheDocument()
    expect(searchBox()).toHaveFocus()
  })

  it('names the tag that hides a meeting, and searches all meetings with the same words', async () => {
    const { user } = renderApp('#/meetings/1')
    await user.click(await screen.findByRole('button', { name: /^Architecture \d/ }))
    expect(searchBox()).toHaveAttribute('placeholder', 'Search with the tag “Architecture”')
    await user.type(searchBox(), 'migration')
    expect(await within(await findResults()).findByText(/^No meetings with the tag “Architecture” match/)).toBeInTheDocument()
    await user.click(within(await findResults()).getByRole('button', { name: 'Search all meetings' }))
    expect(await screen.findByRole('region', { name: 'Weekly sync: release planning' })).toBeInTheDocument()
    expect(searchBox()).toHaveValue('migration')
    expect(searchBox()).toHaveFocus()
    expect(searchBox()).toHaveAttribute('placeholder', 'Search all meetings')
  })

  it('keeps the front page while searching, and folds the tags for the hits', async () => {
    localStorage.setItem('meetingnotes.tagsFolded', '1')
    const { user } = renderApp()
    await screen.findByRole('link', { name: /^Latest meeting/ })
    const heading = () => screen.getByRole('button', { name: 'Tags' })
    await user.click(heading())
    expect(heading()).toHaveAttribute('aria-expanded', 'true')
    await user.type(searchBox(), 'migration')
    await screen.findByRole('list', { name: 'Search results' })
    expect(screen.getByRole('link', { name: /^Latest meeting/ })).toBeInTheDocument()
    expect(heading()).toHaveAttribute('aria-expanded', 'false')
    // Opened by hand it stays open for this search, and the search leaves the usual choice alone.
    await user.click(heading())
    expect(heading()).toHaveAttribute('aria-expanded', 'true')
    await user.clear(searchBox())
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Search' })).not.toBeInTheDocument())
    expect(heading()).toHaveAttribute('aria-expanded', 'true')

    // The other way round: tags that are always folded are folded again after a search.
    await user.click(heading())
    await user.type(searchBox(), 'migration')
    await screen.findByRole('list', { name: 'Search results' })
    await user.click(heading())
    expect(heading()).toHaveAttribute('aria-expanded', 'true')
    await user.clear(searchBox())
    await waitFor(() => expect(heading()).toHaveAttribute('aria-expanded', 'false'))
    expect(localStorage.getItem('meetingnotes.tagsFolded')).toBe('1')
  })

  it('keeps the welcome page while searching before there is a meeting', async () => {
    const { user } = renderApp('#/', 'empty')
    await screen.findByRole('heading', { name: 'Record your first meeting' })
    await user.type(searchBox(), 'zebra')
    expect(await within(await findResults()).findByText('No meetings match “zebra”.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Record your first meeting' })).toBeInTheDocument()
  })

  it('asks for more letters, and treats search syntax as plain words', async () => {
    const { user } = renderApp()
    await user.type(searchBox(), 'm')
    expect(await within(await findResults()).findByText(/^Keep typing/)).toBeInTheDocument()
    await user.clear(searchBox())
    await user.type(searchBox(), 'migration* OR (')
    expect(await within(await findResults()).findByText('No meetings match “migration* OR (”.')).toBeInTheDocument()
  })

  it('works from the keyboard and clears with Escape', async () => {
    const { user } = renderApp()
    await screen.findAllByText('Weekly sync: release planning')
    await user.keyboard('{Control>}k{/Control}')
    expect(searchBox()).toHaveFocus()
    await user.keyboard('export{Enter}')
    await within(await findResults()).findByRole('list', { name: 'Search results' })
    await user.keyboard('{ArrowDown}')
    expect(screen.getByRole('button', { name: /^Weekly sync/ })).toHaveFocus()
    await user.keyboard('{ArrowDown}{Enter}')
    await waitFor(() => expect(window.location.hash).toMatch(/^#\/meetings\/1\?q=export&tab=/))
    searchBox().focus()
    await user.keyboard('{Escape}')
    await screen.findByRole('region', { name: 'All meetings' })
    // The meeting stays open on the hit's tab.
    expect(window.location.hash).toBe('#/meetings/1?tab=notes')
  })

  it.each([
    ['Ctrl+K', '{Control>}k{/Control}'],
    ['/', '/'],
  ])('opens the side menu for %s in a narrow window, but not behind a dialog', async (_, keys) => {
    vi.spyOn(window, 'matchMedia').mockImplementation(
      (query: string) =>
        ({ matches: query.includes('max-width'), media: query, addEventListener: () => undefined, removeEventListener: () => undefined }) as unknown as MediaQueryList,
    )
    const { user } = renderApp('#/?q=export')
    const menu = await screen.findByRole('navigation', { name: 'Meetings and settings' })
    const box = within(menu).getByRole<HTMLInputElement>('searchbox', { name: 'Search meetings' })
    const dialog = document.body.appendChild(document.createElement('dialog'))
    dialog.setAttribute('open', '')
    await user.keyboard(keys)
    expect(menu).not.toHaveAttribute('data-open')
    dialog.remove()

    await user.keyboard(keys)
    expect(menu).toHaveAttribute('data-open')
    expect(box).toHaveFocus()
    expect(box).toHaveValue('export')
    // As in a wide window: what is typed next replaces the old search.
    expect([box.selectionStart, box.selectionEnd]).toEqual([0, 'export'.length])
    await user.keyboard('{Control>}k{/Control}')
    expect(menu).toHaveAttribute('data-open')
    await user.keyboard('{Escape}{Escape}')
    expect(menu).not.toHaveAttribute('data-open')
  })

  it('drops a search still waiting when a hit is opened, so the meeting stays open', async () => {
    const { user } = renderApp('#/?q=export')
    const group = await screen.findByRole('region', { name: 'Weekly sync: release planning' })
    await user.type(searchBox(), 's')
    await user.click(within(group).getByRole('button', { name: /^Weekly sync/ }))
    await waitFor(() => expect(window.location.hash).toBe('#/meetings/1?q=export'))
    await new Promise((resolve) => setTimeout(resolve, SEARCH_DEBOUNCE_MS + 150))
    expect(window.location.hash).toBe('#/meetings/1?q=export')
    expect(searchBox()).toHaveValue('export')
  })

  it('leaves Ctrl+K and / to the notes editor while it has focus', async () => {
    const { user } = renderApp('#/meetings/1?tab=notes')
    const notes = await screen.findByRole('textbox', { name: 'Your notes' })
    await user.click(notes)
    await user.keyboard('{Control>}k{/Control}/')
    expect(notes).toHaveFocus()
    expect((notes as HTMLTextAreaElement).value).toContain('/')
    notes.blur()
    await user.keyboard('{Control>}k{/Control}')
    expect(searchBox()).toHaveFocus()
  })

  it('keeps the query in the address, so back and reload show the same results', async () => {
    const { user } = renderApp('#/?q=export')
    const group = await screen.findByRole('region', { name: 'Weekly sync: release planning' })
    expect(searchBox()).toHaveValue('export')
    await user.click(within(group).getByRole('button', { name: /^Weekly sync/ }))
    await waitFor(() => expect(window.location.hash).toBe('#/meetings/1?q=export'))
    window.history.back()
    await waitFor(() => expect(window.location.hash).toBe('#/?q=export'))
    expect(searchBox()).toHaveValue('export')
  })
})

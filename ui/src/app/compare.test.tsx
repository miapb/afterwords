import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { quickCompares } from '../features/meeting/quickCompares'
import { CLOUD_HOSTS_KEY } from '../lib/cloudHosts'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'
import { openNotes, openTab } from './openTab'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
  quickCompares.clear()
  vi.restoreAllMocks()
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
  return { db, view, user: userEvent.setup() }
}

const page = () => screen.getByRole('main')

const others = () => screen.getByRole('region', { name: 'Notes from others' })

describe('a meeting without a recording', () => {
  it('is made from the sidebar and shows only what such a meeting has', async () => {
    const { user, db } = renderApp('#/meetings/1')
    await user.click(await screen.findByRole('button', { name: 'More ways to start' }))
    await user.click(screen.getByRole('menuitem', { name: 'Notes without a recording' }))
    const dialog = screen.getByRole('dialog', { name: 'New meeting without a recording' })
    await user.click(within(dialog).getByRole('button', { name: 'Create' }))
    expect(within(dialog).getByText('Give the meeting a title.')).toBeInTheDocument()

    await user.type(within(dialog).getByRole('textbox', { name: 'Title' }), 'Notes from the site visit{Enter}')
    expect(await screen.findByRole('heading', { name: 'Notes from the site visit', level: 1 })).toBeInTheDocument()
    const created = db.meetings.find((m) => m.title === 'Notes from the site visit')
    expect(created?.recorded).toBe(false)
    expect(window.location.hash).toBe(`#/meetings/${String(created?.id)}`)

    expect(within(page()).getByText('No recording')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Transcript' })).not.toBeInTheDocument()
    expect(screen.queryByRole('complementary', { name: 'Transcript' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    const menu = screen.getByRole('menu', { name: 'More actions' })
    expect(within(menu).queryByRole('menuitem', { name: /Copy summary/ })).not.toBeInTheDocument()
    expect(within(menu).queryByRole('menuitem', { name: /Retry/ })).not.toBeInTheDocument()
  })
})

describe('compare notes without a meeting', () => {
  it('starts at once on the Compare tab with the form open until two sets are pasted', async () => {
    const { user, db } = renderApp('#/meetings/1')
    await user.click(await screen.findByRole('button', { name: 'More ways to start' }))
    await user.click(screen.getByRole('menuitem', { name: 'Compare notes' }))
    expect(await screen.findByRole('heading', { name: 'Notes comparison', level: 1 })).toBeInTheDocument()
    const created = db.meetings.find((m) => m.title === 'Notes comparison')
    expect(created?.recorded).toBe(false)
    expect(await screen.findByRole('tab', { name: /^Combined summary/ })).toHaveAttribute('aria-selected', 'true')

    for (const [n, author] of [[1, 'Kari'], [2, 'Ola']] as const) {
      const form = await within(others()).findByRole('form', { name: `Notes from person ${String(n)}` })
      expect(within(form).getByRole('textbox', { name: 'Whose notes' })).toHaveFocus()
      await user.type(within(form).getByRole('textbox', { name: 'Whose notes' }), author)
      await user.type(within(form).getByRole('textbox', { name: 'Notes' }), `Notes by ${author}`)
      await user.click(within(form).getByRole('button', { name: 'Add notes' }))
    }
    await waitFor(() => expect(within(others()).queryByRole('form')).not.toBeInTheDocument())
    await waitFor(() => expect(within(others()).getByRole('button', { name: 'Add notes' })).toHaveFocus())
    expect(created?.otherNotes).toHaveLength(2)
    expect(within(others()).getByRole('button', { name: 'Compare and combine' })).toBeInTheDocument()
  })

  it('closes the form on cancel and gives back the Add notes button', async () => {
    const { user } = renderApp('#/meetings/1')
    await user.click(await screen.findByRole('button', { name: 'More ways to start' }))
    await user.click(screen.getByRole('menuitem', { name: 'Compare notes' }))
    await screen.findByRole('heading', { name: 'Notes comparison', level: 1 })
    const form = await within(others()).findByRole('form', { name: 'Notes from person 1' })
    await user.click(within(form).getByRole('button', { name: 'Cancel' }))
    expect(within(others()).queryByRole('form')).not.toBeInTheDocument()
    await waitFor(() => expect(within(others()).getByRole('button', { name: 'Add notes' })).toHaveFocus())
  })
})

describe('notes from others', () => {
  it('has no Combined summary tab on a recording until someone’s notes are added from the menu', async () => {
    const { user, db } = renderApp('#/meetings/4')
    const tab = () => screen.queryByRole('tab', { name: /^Combined summary/ })
    expect(await screen.findByRole('tab', { name: /^Decisions/ })).toBeInTheDocument()
    expect(tab()).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: /^Add someone’s notes/ }))
    expect(tab()).toHaveAttribute('aria-selected', 'true')
    const form = within(others()).getByRole('form', { name: 'Add notes' })
    expect(within(form).getByRole('textbox', { name: 'Whose notes' })).toHaveFocus()
    await user.type(within(form).getByRole('textbox', { name: 'Whose notes' }), 'Colleague A')
    // A look at another tab leaves the way back to what was typed.
    await openTab(user, /^Decisions/)
    await openTab(user, /^Combined summary/)
    expect(within(form).getByRole('textbox', { name: 'Whose notes' })).toHaveValue('Colleague A')
    await user.type(within(form).getByRole('textbox', { name: 'Notes' }), 'We start in March.')
    await user.click(within(form).getByRole('button', { name: 'Add notes' }))
    await within(others()).findByRole('article', { name: 'Notes from Colleague A' })

    // The notes bring the tab from now on, and the menu no longer offers a second way to the same form.
    window.location.hash = '#/meetings/1'
    await screen.findByRole('heading', { level: 1, name: db.meetings.find((m) => m.id === 1)?.title })
    window.location.hash = '#/meetings/4'
    await screen.findByRole('heading', { level: 1, name: db.meetings.find((m) => m.id === 4)?.title })
    expect(tab()).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    expect(screen.queryByRole('menuitem', { name: /^Add someone’s notes/ })).not.toBeInTheDocument()
  })

  it('adds pasted notes, refuses the owner names, edits and deletes', async () => {
    const { user, db } = renderApp('#/meetings/12')
    await openTab(user, /^Combined summary/)
    await user.click(await screen.findByRole('button', { name: 'Add notes' }))
    const form = screen.getByRole('form', { name: 'Add notes' })
    await user.type(within(form).getByRole('textbox', { name: 'Whose notes' }), 'me')
    await user.type(within(form).getByRole('textbox', { name: 'Notes' }), '- Delivery in March')
    await user.click(within(form).getByRole('button', { name: 'Add notes' }))
    expect(within(form).getByText("Use the other person's name, not Me or You.")).toBeInTheDocument()
    expect(within(form).getByRole('textbox', { name: 'Whose notes' })).toHaveAttribute('aria-invalid', 'true')

    await user.clear(within(form).getByRole('textbox', { name: 'Whose notes' }))
    await user.type(within(form).getByRole('textbox', { name: 'Whose notes' }), 'Colleague A')
    await user.click(within(form).getByRole('button', { name: 'Add notes' }))
    const note = await within(others()).findByRole('article', { name: 'Notes from Colleague A' })
    expect(within(note).getByText('- Delivery in March')).toBeInTheDocument()
    expect(db.meetings.find((m) => m.id === 12)?.otherNotes).toHaveLength(1)
    expect(within(others()).getByRole('button', { name: 'Add notes' })).toHaveFocus()

    await user.click(within(note).getByRole('button', { name: 'Edit the notes from Colleague A' }))
    const edit = screen.getByRole('form', { name: 'Edit the notes from Colleague A' })
    await user.type(within(edit).getByRole('textbox', { name: 'Notes' }), '\n- Price list next week')
    await user.click(within(edit).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(db.meetings.find((m) => m.id === 12)?.otherNotes[0]?.body_markdown).toContain('Price list'))

    await user.click(await within(others()).findByRole('button', { name: 'Delete the notes from Colleague A' }))
    const confirm = screen.getByRole('dialog', { name: 'Delete these notes?' })
    await user.click(within(confirm).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(db.meetings.find((m) => m.id === 12)?.otherNotes).toHaveLength(0))
    await waitFor(() => expect(within(others()).getByRole('heading', { name: 'Notes from others' })).toHaveFocus())
    expect(within(others()).queryByRole('article')).not.toBeInTheDocument()
  })

  it('reads a .md file into the form and turns other files away', async () => {
    const { user } = renderApp('#/meetings/12')
    await openTab(user, /^Combined summary/)
    await user.click(await screen.findByRole('button', { name: 'Add notes' }))
    const form = screen.getByRole('form', { name: 'Add notes' })
    const input = form.querySelector<HTMLInputElement>('input[type="file"]')
    if (!input) throw new Error('no file input')

    fireEvent.change(input, { target: { files: [new File(['%PDF'], 'notes.pdf', { type: 'application/pdf' })] } })
    expect(await within(form).findByText('Only .md and .txt files can be added.')).toBeInTheDocument()

    fireEvent.change(input, { target: { files: [new File(['- From the file'], 'notes.md', { type: 'text/markdown' })] } })
    await waitFor(() => expect(within(form).getByRole('textbox', { name: 'Notes' })).toHaveValue('- From the file'))
    expect(within(form).queryByText('Only .md and .txt files can be added.')).not.toBeInTheDocument()
  })

  it('asks before throwing away typed notes, once', async () => {
    const { user } = renderApp('#/meetings/12')
    await openTab(user, /^Combined summary/)
    await user.click(await screen.findByRole('button', { name: 'Add notes' }))
    let form = screen.getByRole('form', { name: 'Add notes' })
    await user.click(within(form).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('form', { name: 'Add notes' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Add notes' }))
    form = screen.getByRole('form', { name: 'Add notes' })
    await user.type(within(form).getByRole('textbox', { name: 'Notes' }), '- A point')
    await user.keyboard('{Escape}')
    const confirm = screen.getByRole('dialog', { name: 'Discard these notes?' })
    await user.click(within(confirm).getByRole('button', { name: 'Keep editing' }))
    expect(within(form).getByRole('textbox', { name: 'Notes' })).toHaveValue('- A point')

    await user.click(within(form).getByRole('button', { name: 'Cancel' }))
    await user.click(within(screen.getByRole('dialog', { name: 'Discard these notes?' })).getByRole('button', { name: 'Discard' }))
    expect(screen.queryByRole('form', { name: 'Add notes' })).not.toBeInTheDocument()
  })

  it('checks the limits before sending', async () => {
    const { user, db } = renderApp('#/meetings/12')
    await openTab(user, /^Combined summary/)
    await user.click(await screen.findByRole('button', { name: 'Add notes' }))
    const form = screen.getByRole('form', { name: 'Add notes' })
    fireEvent.change(within(form).getByRole('textbox', { name: 'Whose notes' }), { target: { value: 'A'.repeat(101) } })
    fireEvent.change(within(form).getByRole('textbox', { name: 'Notes' }), { target: { value: 'x'.repeat(100_001) } })
    await user.click(within(form).getByRole('button', { name: 'Add notes' }))
    expect(within(form).getByText('The name can be at most 100 characters.')).toBeInTheDocument()
    expect(within(form).getByText(/^The notes can be at most 100,000 characters/)).toBeInTheDocument()
    expect(db.meetings.find((m) => m.id === 12)?.otherNotes).toHaveLength(0)
  })

  it('stops at 20 notes', async () => {
    const { db } = renderApp('#/meetings/12')
    const meeting = db.meetings.find((m) => m.id === 12)
    if (!meeting) throw new Error('no meeting')
    meeting.otherNotes = Array.from({ length: 20 }, (_, i) => ({
      id: 100 + i,
      meeting_id: 12,
      author: `Colleague ${String(i + 1)}`,
      body_markdown: '- A point',
      created_at: meeting.started_at,
      updated_at: meeting.started_at,
    }))
    await openTab(null, /^Combined summary/)
    expect(await screen.findByRole('button', { name: 'Add notes' })).toBeDisabled()
    expect(screen.getByText('A meeting holds at most 20 added notes.')).toBeInTheDocument()
  })
})

describe('compare and combine', () => {
  it('asks once before the first cloud run, then shows the run in the page and the list', async () => {
    const { user, db } = renderApp('#/meetings/11')
    await openTab(user, /^Combined summary/)
    const compare = await screen.findByRole('button', { name: 'Compare and combine' })
    await waitFor(() => expect(compare).not.toHaveAttribute('aria-disabled'))
    await user.click(compare)
    const notice = screen.getByRole('dialog', { name: 'Compare with Claude (API key)?' })
    expect(within(notice).getByText(/are sent to Anthropic \(api\.anthropic\.com\) to write the comparison/)).toBeInTheDocument()
    await user.click(within(notice).getByRole('button', { name: 'Cancel' }))
    expect(db.jobs.some((j) => j.meeting_id === 11)).toBe(false)

    await user.click(compare)
    await user.click(
      within(screen.getByRole('dialog', { name: 'Compare with Claude (API key)?' })).getByRole('button', { name: 'Continue' }),
    )
    expect(localStorage.getItem(CLOUD_HOSTS_KEY)).toBe(JSON.stringify(['api.anthropic.com']))
    const status = await screen.findByText('Comparing the notes…')
    // One engine call has no progress to show: words only, and the bar waits instead of counting.
    const live = status.closest('[aria-live]')
    expect(live).toHaveTextContent(/^Comparing the notes…$/)
    expect(live?.parentElement).not.toHaveTextContent(/%/)
    expect(screen.getByRole('progressbar', { name: 'Comparison progress' })).toHaveAttribute('aria-valuenow', '0')
    // The button that started the run keeps focus, and cannot start another.
    expect(compare).toHaveFocus()
    expect(compare).toHaveAttribute('aria-disabled', 'true')
    await user.click(compare)
    expect(db.jobs.filter((j) => j.meeting_id === 11)).toHaveLength(1)
    const job = db.jobs.find((j) => j.meeting_id === 11)
    expect(job).toMatchObject({ kind: 'compare', engine: 'claude_api' })

    const row = within(screen.getByRole('region', { name: 'All meetings' })).getByRole('button', { name: /Planning workshop/ })
    expect(within(row).getByText('Comparing notes')).toBeInTheDocument()
    expect(within(row).queryByText(/Processing|failed/i)).not.toBeInTheDocument()
    expect(within(page()).queryByText(/Processing/)).not.toBeInTheDocument()

    // Finish the run at once instead of waiting the mock's six seconds.
    if (job) db.jobStarted.set(job.id, Date.now() - 60_000)
    expect(await screen.findByRole('group', { name: 'Combined summary' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Compare again' })).toBeInTheDocument()
  })

  it('names the general engine and its host before a hosted run', async () => {
    const { user, db } = renderApp('#/meetings/11')
    const meeting = db.meetings.find((m) => m.id === 11)
    if (meeting) meeting.engine = 'openai'
    await openTab(user, /^Combined summary/)
    const compare = await screen.findByRole('button', { name: 'Compare and combine' })
    await waitFor(() => expect(compare).not.toHaveAttribute('aria-disabled'))
    await user.click(compare)
    const notice = screen.getByRole('dialog', { name: 'Compare with llm.example.test?' })
    expect(within(notice).getByText(/are sent to llm\.example\.test to write the comparison/)).toBeInTheDocument()
  })

  it('asks once more for a meeting the engine has only read on this PC', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['llm.example.test']))
    const { user, db } = renderApp('#/meetings/11')
    const meeting = db.meetings.find((m) => m.id === 11)
    if (meeting) meeting.engine = 'openai'
    const read = db.summaries[0]
    if (read) db.summaries.push({ ...read, id: 9_999, meeting_id: 11, engine: 'openai', destination: 'this PC (localhost)' })
    await openTab(user, /^Combined summary/)
    const compare = await screen.findByRole('button', { name: 'Compare and combine' })
    await waitFor(() => expect(compare).not.toHaveAttribute('aria-disabled'))
    await user.click(compare)
    const notice = screen.getByRole('dialog', { name: 'Compare with llm.example.test?' })
    expect(notice).toHaveTextContent(/every summary and answer for this meeting was made on this PC\. .* are sent to llm\.example\.test/)
    expect(db.jobs.some((j) => j.meeting_id === 11)).toBe(false)
  })

  it('asks again for a host it was not asked about, and keeps only host names', async () => {
    localStorage.setItem('meetingnotes.compareCloudAcknowledged', 'true')
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['llm.example.test']))
    const { user, db } = renderApp('#/meetings/11')
    db.engines.openai = { ...db.engines.openai, baseUrl: 'https://llm2.example.test/v1' }
    const meeting = db.meetings.find((m) => m.id === 11)
    if (meeting) meeting.engine = 'openai'
    await openTab(user, /^Combined summary/)
    const compare = await screen.findByRole('button', { name: 'Compare and combine' })
    await waitFor(() => expect(compare).not.toHaveAttribute('aria-disabled'))
    await user.click(compare)
    const notice = screen.getByRole('dialog', { name: 'Compare with llm2.example.test?' })
    await user.click(within(notice).getByRole('button', { name: 'Continue' }))
    expect(localStorage.getItem(CLOUD_HOSTS_KEY)).toBe(JSON.stringify(['llm.example.test', 'llm2.example.test']))
    expect(localStorage.getItem('meetingnotes.compareCloudAcknowledged')).toBeNull()
  })

  it('does not ask again for a host already agreed to', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['llm.example.test']))
    const { user, db } = renderApp('#/meetings/11')
    const meeting = db.meetings.find((m) => m.id === 11)
    if (meeting) meeting.engine = 'openai'
    await openTab(user, /^Combined summary/)
    const compare = await screen.findByRole('button', { name: 'Compare and combine' })
    await waitFor(() => expect(compare).not.toHaveAttribute('aria-disabled'))
    await user.click(compare)
    expect(screen.queryByRole('dialog', { name: /^Compare with/ })).not.toBeInTheDocument()
    expect(await screen.findByText(/^Comparing the notes/)).toBeInTheDocument()
  })

  it('does not ask with the general engine pointed at this PC', async () => {
    const { user, db } = renderApp('#/meetings/11')
    db.engines.openai = { ...db.engines.openai, baseUrl: 'http://127.0.0.1:1234/v1', keySet: false }
    const meeting = db.meetings.find((m) => m.id === 11)
    if (meeting) meeting.engine = 'openai'
    await openTab(user, /^Combined summary/)
    const compare = await screen.findByRole('button', { name: 'Compare and combine' })
    await waitFor(() => expect(compare).not.toHaveAttribute('aria-disabled'))
    await user.click(compare)
    expect(screen.queryByRole('dialog', { name: /^Compare with/ })).not.toBeInTheDocument()
    expect(await screen.findByText(/^Comparing the notes/)).toBeInTheDocument()
  })

  it('does not ask with a local engine', async () => {
    const { user, db } = renderApp('#/meetings/11')
    const meeting = db.meetings.find((m) => m.id === 11)
    if (meeting) meeting.engine = 'ollama'
    await openTab(user, /^Combined summary/)
    const compare = await screen.findByRole('button', { name: 'Compare and combine' })
    await waitFor(() => expect(compare).not.toHaveAttribute('aria-disabled'))
    await user.click(compare)
    expect(screen.queryByRole('dialog', { name: /^Compare with/ })).not.toBeInTheDocument()
    expect(await screen.findByText(/^Comparing the notes/)).toBeInTheDocument()
  })

  it('says why a run failed and retries it', async () => {
    const { user, db } = renderApp('#/meetings/13')
    await openTab(user, /^Combined summary/)
    expect(
      await screen.findByText('The comparison could not be written: Ollama is not running at http://127.0.0.1:11434.'),
    ).toBeInTheDocument()
    const row = within(screen.getByRole('region', { name: 'All meetings' })).getByRole('button', { name: /Team retro/ })
    expect(within(row).queryByText(/failed/i)).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText(/^Comparing the notes/)).toBeInTheDocument()
    expect(db.jobs.filter((j) => j.meeting_id === 13 && j.kind === 'compare')).toHaveLength(2)
  })

  it('asks before a retry of a meeting the engine has only read on this PC', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['llm.example.test']))
    const { user, db } = renderApp('#/meetings/13')
    const failed = db.jobs.find((j) => j.meeting_id === 13 && j.kind === 'compare')
    const read = db.summaries[0]
    if (!failed || !read) throw new Error('no failed run')
    Object.assign(failed, { engine: 'openai', destination: 'http://localhost:1234' })
    db.summaries.push({ ...read, id: 9_999, meeting_id: 13, engine: 'openai', destination: 'this PC (localhost)' })
    db.comparisons = db.comparisons.filter((c) => c.meeting_id !== 13)
    await openTab(user, /^Combined summary/)
    const retry = await screen.findByRole('button', { name: 'Retry with llm.example.test' })
    await user.click(retry)
    const notice = screen.getByRole('dialog', { name: 'Compare with llm.example.test?' })
    expect(notice).toHaveTextContent(/every summary and answer for this meeting was made on this PC\. .* are sent to llm\.example\.test/)
    await user.click(within(notice).getByRole('button', { name: 'Cancel' }))
    expect(retry).toHaveFocus()
    expect(db.jobs.filter((j) => j.meeting_id === 13 && j.kind === 'compare')).toHaveLength(1)

    await user.click(retry)
    await user.click(within(screen.getByRole('dialog', { name: 'Compare with llm.example.test?' })).getByRole('button', { name: 'Continue' }))
    expect(await screen.findByText(/^Comparing the notes/)).toBeInTheDocument()
  })

  it('explains why it cannot compare yet', async () => {
    const { db } = renderApp('#/meetings/12')
    const meeting = db.meetings.find((m) => m.id === 12)
    meeting?.otherNotes.push({
      id: 99,
      meeting_id: 12,
      author: 'Colleague A',
      body_markdown: '- A point',
      created_at: meeting.started_at,
      updated_at: meeting.started_at,
    })
    await openTab(null, /^Combined summary/)
    const compare = await screen.findByRole('button', { name: 'Compare and combine' })
    await waitFor(() => expect(compare).toHaveAttribute('aria-disabled', 'true'))
    await waitFor(() => expect(compare).toHaveAccessibleDescription('The meeting needs at least two notes with text to compare.'))
  })
})

describe('the result', () => {
  it('has no line on what the comparison found: the Differences tab says it', async () => {
    const { user } = renderApp('#/meetings/10')
    await openTab(user, /^Combined summary/)
    const result = await screen.findByRole('region', { name: 'Combined summary' })
    expect(within(result).queryByText(/points only in one/)).not.toBeInTheDocument()
    expect(within(result).queryByRole('button', { name: 'See the differences' })).not.toBeInTheDocument()
  })

  it('saves edits to the combined summary and asks before comparing again', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['api.anthropic.com']))
    const { user, db } = renderApp('#/meetings/10')
    await openTab(user, /^Combined summary/)
    // Read as formatted text until it is clicked, or the pencil is chosen.
    const shown = await screen.findByRole('group', { name: 'Combined summary' })
    expect(screen.queryByRole('textbox', { name: 'Combined summary' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Edit the combined summary' }))
    const editor = screen.getByRole('textbox', { name: 'Combined summary' })
    await waitFor(() => expect(editor).toHaveFocus())
    expect(shown).not.toBeInTheDocument()
    await user.type(editor, 'Checked with the board.')
    expect(await window.meetingNotes?.flushNotes()).toBe(true)
    const latest = db.comparisons.find((c) => c.id === 2)
    expect(latest?.body_markdown).toContain('Checked with the board.')
    expect(latest?.edited).toBe(true)
    expect(await screen.findByText('Edited')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Compare again' }))
    const confirm = screen.getByRole('dialog', { name: 'Compare again?' })
    expect(within(confirm).getByText('Your edited combined summary is kept as an earlier version.')).toBeInTheDocument()
    await user.click(within(confirm).getByRole('button', { name: 'Compare again' }))
    expect(await screen.findByText(/^Comparing the notes/)).toBeInTheDocument()
    // An edit typed during the run could land after its last check, so editing waits.
    const paused = screen.getByRole('group', { name: 'Combined summary' })
    expect(screen.queryByRole('textbox', { name: 'Combined summary' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit the combined summary' })).not.toBeInTheDocument()
    expect(paused).toHaveAccessibleDescription('Editing is paused while the notes are compared.')
  })

  it('edits the combined summary on a click and gives the pencil the focus on Escape', async () => {
    const { user } = renderApp('#/meetings/10')
    await openTab(user, /^Combined summary/)
    const shown = await screen.findByRole('group', { name: 'Combined summary' })
    await user.click(shown)
    const editor = screen.getByRole('textbox', { name: 'Combined summary' })
    await waitFor(() => expect(editor).toHaveFocus())
    await user.keyboard('{Escape}')
    expect(editor).not.toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Edit the combined summary' })).toHaveFocus())
  })

  it('fails a run when the combined summary was edited meanwhile', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['api.anthropic.com']))
    const { user, db } = renderApp('#/meetings/10')
    await openTab(user, /^Combined summary/)
    const compare = await screen.findByRole('button', { name: 'Compare again' })
    await waitFor(() => expect(compare).not.toHaveAttribute('aria-disabled'))
    await user.click(compare)
    await screen.findByText(/^Comparing the notes/)

    // As if a queued run's draft was edited just before the run started.
    const latest = db.comparisons.find((c) => c.id === 2)
    if (latest) latest.edited_at = new Date().toISOString()
    const job = db.jobs.find((j) => j.meeting_id === 10 && j.state === 'running' && j.kind === 'compare')
    if (job) db.jobStarted.set(job.id, Date.now() - 60_000)
    expect(
      await screen.findByText(
        'The comparison could not be written: The combined notes were edited after this run was started. Start a new comparison.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Compare again' })).not.toHaveAttribute('aria-disabled')
  })

  it('does not wait for a transcript while comparing', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['api.anthropic.com']))
    const { user, db } = renderApp('#/meetings/10')
    const meeting = db.meetings.find((m) => m.id === 10)
    if (meeting) meeting.segments = []
    await openTab(user, /^Combined summary/)
    const compare = await screen.findByRole('button', { name: 'Compare again' })
    await waitFor(() => expect(compare).not.toHaveAttribute('aria-disabled'))
    await user.click(compare)
    await screen.findByText('Comparing the notes…')
    const drawer = screen.getByRole('complementary', { name: 'Transcript' })
    expect(await within(drawer).findByText('No speech was found in this recording.')).toBeInTheDocument()
    expect(within(drawer).queryByText(/appears here when transcription is done/)).not.toBeInTheDocument()
  })

  it('says when the notes changed after the comparison', async () => {
    const { user } = renderApp('#/meetings/10')
    await openTab(user, /^Combined summary/)
    await screen.findByRole('region', { name: 'Combined summary' })
    expect(screen.queryByText('The notes have changed since this comparison was made.')).not.toBeInTheDocument()

    await user.click(within(others()).getByRole('button', { name: 'Delete the notes from Colleague A' }))
    await user.click(within(screen.getByRole('dialog', { name: 'Delete these notes?' })).getByRole('button', { name: 'Delete' }))
    expect(await screen.findByText('The notes have changed since this comparison was made.')).toBeInTheDocument()
  })

  it('says so when your own notes change too', async () => {
    const { user } = renderApp('#/meetings/10')
    await openNotes(user)
    await user.type(await screen.findByRole('textbox', { name: 'Your notes' }), '- One more point')
    await window.meetingNotes?.flushNotes()
    await openTab(user, /^Combined summary/)
    expect(await screen.findByText('The notes have changed since this comparison was made.')).toBeInTheDocument()
  })

  it('shows an earlier version read-only', async () => {
    const { user } = renderApp('#/meetings/10')
    await openTab(user, /^Combined summary/)
    await user.click(await screen.findByRole('button', { name: '2 versions of the combined summary' }))
    const items = screen.getAllByRole('menuitemradio')
    const older = items.at(-1)
    if (!older) throw new Error('no older version')
    await user.click(older)
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Edit the combined summary' })).not.toBeInTheDocument())
    expect(screen.getByRole('group', { name: 'Combined summary' })).toBeInTheDocument()
    expect(screen.getByText(/^An earlier version/)).toBeInTheDocument()

    // The view shows the same version, and says so.
    await openTab(user, /^Differences/)
    const view = await screen.findByRole('region', { name: 'Differences' })
    expect(within(view).getByText('An earlier version, shown as it was saved.')).toBeInTheDocument()
    expect(within(view).getByText('No disagreements found.')).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Differences' })).toHaveAttribute('aria-selected', 'true')
  })

  it('opens search hits in notes from others and the combined summary', async () => {
    const { user } = renderApp('#/meetings/10?q=pilot')
    await user.click(await screen.findByRole('button', { name: /^Colleague A's notes/ }))
    await waitFor(() => expect(window.location.hash).toMatch(/tab=others&line=\d+/))
    const combined = screen.getAllByRole('button', { name: /^Combined summary/ }).find((b) => b.hasAttribute('data-search-result'))
    if (!combined) throw new Error('no combined hit')
    await user.click(combined)
    await waitFor(() => expect(window.location.hash).toMatch(/tab=combined$/))
  })

  it('offers the combined summary and the notes from others to copy', async () => {
    const { user } = renderApp('#/meetings/10')
    await user.click(await screen.findByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Copy' }))
    const dialog = screen.getByRole('dialog', { name: 'Copy' })
    expect(within(dialog).getByRole('checkbox', { name: 'Combined summary' })).toBeChecked()
    expect(within(dialog).getByRole('checkbox', { name: 'Notes from others' })).not.toBeChecked()
  })
})

describe('the comparison view', () => {
  const toggle = () => screen.getByRole('tab', { name: /^Differences/ })
  const view = () => screen.getByRole('region', { name: 'Differences' })
  const topic = (name: string) => {
    const item = within(view()).getByRole('heading', { name, level: 4 }).closest('li')
    if (!item) throw new Error(`no section for ${name}`)
    return item
  }

  it('is a tab, with the number left to choose', async () => {
    const { user } = renderApp('#/meetings/10')
    const button = await screen.findByRole('tab', { name: 'Differences, 3 left to choose' })
    expect(button).toHaveAttribute('aria-selected', 'false')

    await user.click(button)
    expect(button).toHaveAttribute('aria-selected', 'true')
    expect(window.location.hash).toBe('#/meetings/10?tab=comparison')
    expect(within(view()).getByRole('heading', { name: 'Differences', level: 2 })).toBeInTheDocument()
    // Chosen from the tab row: the focus stays on the tab.
    expect(button).toHaveFocus()

    await user.click(within(topic('How long the pilot runs')).getByRole('radio', { name: /^Colleague A/ }))
    expect(button).toHaveAccessibleName('Differences, 2 left to choose')
    await user.click(within(view()).getByRole('button', { name: 'Accept suggestions' }))
    await user.click(within(topic('When the board gets the plan')).getByRole('radio', { name: 'Keep both' }))
    // Nothing left to choose: the count goes.
    expect(button).toHaveAccessibleName('Differences')

    await openTab(user, 'Summary')
    expect(window.location.hash).toBe('#/meetings/10')
    expect(screen.queryByRole('region', { name: 'Differences' })).not.toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Summary' })).toHaveFocus()
  })

  it('goes back to the notes page with Back and gives focus to the toggle', async () => {
    const { user } = renderApp('#/meetings/10')
    await openTab(user, /^Combined summary/)
    await openTab(user, /^Differences/)
    await screen.findByRole('region', { name: 'Differences' })
    window.history.back()
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Differences' })).not.toBeInTheDocument())
    expect(window.location.hash).toBe('#/meetings/10')
    expect(toggle()).toHaveFocus()
  })

  it('is not offered without a comparison, and has no count without disagreements', async () => {
    renderApp('#/meetings/11')
    await openTab(null, /^Combined summary/)
    await screen.findByRole('button', { name: 'Compare and combine' })
    expect(screen.queryByRole('tab', { name: /^Differences/ })).not.toBeInTheDocument()
    stop?.()

    renderApp('#/meetings/13')
    expect(await screen.findByRole('tab', { name: 'Differences' })).toBeInTheDocument()
  })

  it('opens from the address and leaves it when another meeting is opened', async () => {
    const { user } = renderApp('#/meetings/10?tab=comparison')
    await screen.findByRole('region', { name: 'Differences' })
    await user.click(within(screen.getByRole('region', { name: 'All meetings' })).getByRole('button', { name: /Team retro/ }))
    await waitFor(() => expect(window.location.hash).toBe('#/meetings/13'))
    await openTab(user, /^Combined summary/)
    expect(await screen.findByRole('region', { name: 'Combined summary' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Differences' })).not.toBeInTheDocument()
  })

  it('puts the disagreements first, one section each with its claims to choose from, then the rest', async () => {
    renderApp('#/meetings/14?tab=comparison')
    await screen.findByRole('region', { name: 'Differences' })
    const titles = within(view())
      .getAllByRole('heading', { level: 3 })
      .map((h) => h.textContent)
    expect(titles).toEqual(['Disagreements 3', 'Only in one 4', 'In both (2)'])
    expect(within(view()).getAllByRole('heading', { level: 4 }).slice(0, 3).map((h) => h.textContent)).toEqual([
      'When the sprint starts',
      'How many users to interview',
      'Who runs the interviews',
    ])

    // Three notes: three claims, yours first, then one more choice to keep them all.
    const group = within(view()).getByRole('group', { name: 'When the sprint starts' })
    expect(within(group).getAllByRole('checkbox').map((r) => r.closest('label')?.textContent)).toEqual([
      'YouMonday the 12th.',
      'Colleague AWednesday the 14th.',
      'Colleague BMonday the 12th, with the kickoff in the afternoon.',
      'Keep all',
    ])
    expect(within(group).getAllByRole('checkbox').every((r) => !(r as HTMLInputElement).checked)).toBe(true)
    // Two of the three said something on this one, so it has two claims and "Keep both".
    expect(within(view()).getByRole('radiogroup', { name: 'Who runs the interviews' })).toHaveTextContent(/Keep both$/)

    // No recording: only read out, and before the claims, as the evidence is when there is some.
    const section = topic('When the sprint starts')
    const recording = within(section).getByText('In the recording:').parentElement
    expect(recording).toHaveTextContent('In the recording: This meeting has no recording.')
    expect(group.compareDocumentPosition(recording as Node) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy()
    expect(recording).toHaveClass('visually-hidden')
    expect(section).toHaveClass('item')
    expect(within(view()).queryByText(/Supported by the recording/)).not.toBeInTheDocument()

    const only = screen.getByRole('region', { name: 'Only in one 4' })
    expect(within(only).getAllByRole('heading', { level: 4 }).map((h) => h.textContent)).toEqual([
      'Only in your notes',
      'Only in the notes from Colleague A',
      'Only in the notes from Colleague B',
    ])
  })

  it('says what the recording supports and opens the drawer at its line', async () => {
    const { user } = renderApp('#/meetings/10?tab=comparison')
    await screen.findByRole('region', { name: 'Differences' })
    expect(within(view()).getAllByText('The transcript is evidence, not the truth. Check before you send.')).toHaveLength(1)
    expect(within(view()).getByText('3 left to choose. The recording suggests an answer for 2 of them.')).toHaveAttribute('aria-live', 'polite')

    const length = topic('How long the pilot runs')
    expect(within(length).getByRole('radio', { name: /^Colleague A.*Four weeks\..*Supported by the recording$/ })).toBeInTheDocument()
    expect(within(length).getByRole('radio', { name: /^You/ })).not.toHaveAccessibleName(/Supported/)
    expect(within(length).getByText(/Four weeks is confirmed; the training comes before the pilot\./)).toBeInTheDocument()
    expect(within(topic('Where the pilot starts')).getByRole('radio', { name: /^You.*In the east.*Supported by the recording$/ })).toBeInTheDocument()
    expect(within(topic('When the board gets the plan')).getByText(/Nothing in the recording settles this one\./)).toBeInTheDocument()

    const [first] = within(length).getAllByRole('button', { name: /^Open the transcript at/ })
    if (!first) throw new Error('no line')
    await user.click(first)
    await waitFor(() => expect(window.location.hash).toMatch(/^#\/meetings\/10\?tab=comparison&line=\d+$/))
    const drawer = screen.getByRole('complementary', { name: 'Transcript' })
    expect(within(drawer).getByText(/Right, east first then/).closest('li')).toHaveAttribute('aria-current', 'true')
    expect(view()).toBeInTheDocument()
  })

  it('keeps several of three claims open, or all, with checkboxes', async () => {
    const { user, db } = renderApp('#/meetings/10?tab=comparison')
    const first = db.comparisons.find((c) => c.id === 2)?.disagreements[0]
    const second = first?.claims[1]
    if (!first || !second) throw new Error('no disagreement')
    first.claims.push({ source: { ...second.source, label: 'C', author: 'Colleague B' }, text: 'Five weeks.' })
    await screen.findByRole('region', { name: 'Differences' })
    const group = within(topic('How long the pilot runs'))
    expect(group.queryByRole('radio')).not.toBeInTheDocument()
    await user.click(group.getByRole('checkbox', { name: /^You/ }))
    await waitFor(() => expect(first.choice).toEqual({ kind: 'claim', claim: 0 }))
    await user.click(group.getByRole('checkbox', { name: /^Colleague B/ }))
    await waitFor(() => expect(first.choice).toEqual({ kind: 'several', claim: null, claims: [0, 2] }))
    expect(group.getByRole('checkbox', { name: /^Colleague A/ })).not.toBeChecked()
    await user.click(group.getByRole('checkbox', { name: /^Colleague A/ }))
    await waitFor(() => expect(first.choice).toEqual({ kind: 'both', claim: null }))
    expect(group.getByRole('checkbox', { name: 'Keep all' })).toBeChecked()
    await user.click(group.getByRole('checkbox', { name: /^You/ }))
    await waitFor(() => expect(first.choice).toEqual({ kind: 'several', claim: null, claims: [1, 2] }))
    // Another topic with two claims still has radios.
    expect(within(topic('Where the pilot starts')).getAllByRole('radio')).toHaveLength(3)
  })

  it('chooses at once, keeps focus, and puts a choice back when it is not saved', async () => {
    const { user, db } = renderApp('#/meetings/10?tab=comparison')
    await screen.findByRole('region', { name: 'Differences' })
    const theirs = within(topic('How long the pilot runs')).getByRole('radio', { name: /^Colleague A/ })
    await user.click(theirs)
    expect(theirs).toBeChecked()
    expect(theirs).toHaveFocus()
    expect(within(view()).getByText('2 left to choose. The recording suggests an answer for 1 of them.')).toBeInTheDocument()
    await waitFor(() => expect(db.comparisons.find((c) => c.id === 2)?.disagreements[0]?.choice).toEqual({ kind: 'claim', claim: 1 }))

    // Arrow keys move within one topic's group, as radios do.
    await user.keyboard('{ArrowUp}')
    const mine = within(topic('How long the pilot runs')).getByRole('radio', { name: /^You/ })
    expect(mine).toBeChecked()
    expect(mine).toHaveFocus()

    db.choicesFailure = { status: 500, detail: 'database is locked' }
    const later = within(topic('When the board gets the plan')).getByRole('radio', { name: /^Colleague A/ })
    await user.click(later)
    expect(await within(topic('When the board gets the plan')).findByRole('alert')).toHaveTextContent(
      /^Your choice was not saved, so they are back as they were/,
    )
    expect(later).not.toBeChecked()
    expect(later).toHaveFocus()
    expect(mine).toBeChecked()
  })

  it('keeps the last of quick choices, and still says when an earlier one was not saved', async () => {
    const { db } = renderApp('#/meetings/10?tab=comparison')
    await screen.findByRole('region', { name: 'Differences' })
    const length = topic('How long the pilot runs')
    const mine = within(length).getByRole('radio', { name: /^You/ })
    db.choicesFailure = { status: 500, detail: 'database is locked', times: 1 }
    fireEvent.click(within(length).getByRole('radio', { name: /^Colleague A/ }))
    fireEvent.click(within(length).getByRole('radio', { name: 'Keep both' }))
    fireEvent.click(mine)
    await waitFor(() => expect(mine).toBeChecked())

    expect(await within(length).findByRole('alert')).toHaveTextContent(/^Your choice was not saved/)
    await waitFor(() => expect(db.comparisons.find((c) => c.id === 2)?.disagreements[0]?.choice).toEqual({ kind: 'claim', claim: 0 }))
    expect(mine).toBeChecked()
  })

  it('shows the disagreements without choices when the service has none', async () => {
    const { db } = renderApp('#/meetings/10?tab=comparison')
    db.beforeChoices = true
    await screen.findByRole('region', { name: 'Differences' })
    expect(within(topic('How long the pilot runs')).getByText('Four weeks.')).toBeInTheDocument()
    expect(within(view()).getAllByRole('heading', { level: 4 }).slice(0, 3).map((h) => h.textContent)).toEqual([
      'How long the pilot runs',
      'Where the pilot starts',
      'When the board gets the plan',
    ])
    expect(within(view()).queryByRole('radio')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Accept suggestions' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Clear choices' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Update combined summary with your choices' })).not.toBeInTheDocument()
  })

  it('accepts the suggestions without changing a choice already made', async () => {
    const { user, db } = renderApp('#/meetings/10?tab=comparison')
    await screen.findByRole('region', { name: 'Differences' })
    await user.click(within(topic('How long the pilot runs')).getByRole('radio', { name: 'Keep both' }))
    const accept = within(view()).getByRole('button', { name: 'Accept suggestions' })
    // Quiet: the blue button is the update, once everything is chosen.
    expect(accept).not.toHaveClass('primary')
    await user.click(accept)

    expect(within(topic('How long the pilot runs')).getByRole('radio', { name: 'Keep both' })).toBeChecked()
    expect(within(topic('Where the pilot starts')).getByRole('radio', { name: /^You/ })).toBeChecked()
    for (const radio of within(topic('When the board gets the plan')).getAllByRole('radio')) expect(radio).not.toBeChecked()
    expect(within(view()).getByText('1 left to choose.')).toBeInTheDocument()
    // Nothing more to accept, and still focused.
    expect(accept).toHaveAttribute('aria-disabled', 'true')
    expect(accept).toHaveFocus()
    await waitFor(() =>
      expect(db.comparisons.find((c) => c.id === 2)?.disagreements.map((d) => d.choice)).toEqual([
        { kind: 'both', claim: null },
        { kind: 'claim', claim: 0 },
        null,
      ]),
    )
  })

  it('clears the choices after asking', async () => {
    const { user, db } = renderApp('#/meetings/10?tab=comparison')
    await screen.findByRole('region', { name: 'Differences' })
    const clear = within(view()).getByRole('button', { name: 'Clear choices' })
    expect(clear).toHaveAttribute('aria-disabled', 'true')
    await user.click(clear)
    expect(screen.queryByRole('dialog', { name: 'Clear every choice?' })).not.toBeInTheDocument()

    await user.click(within(view()).getByRole('button', { name: 'Accept suggestions' }))
    expect(clear).not.toHaveAttribute('aria-disabled')
    await user.click(clear)
    await user.click(within(screen.getByRole('dialog', { name: 'Clear every choice?' })).getByRole('button', { name: 'Cancel' }))
    expect(clear).toHaveFocus()
    expect(within(view()).getByText('1 left to choose.')).toBeInTheDocument()

    await user.click(clear)
    await user.click(within(screen.getByRole('dialog', { name: 'Clear every choice?' })).getByRole('button', { name: 'Clear choices' }))
    expect(within(view()).getByText('3 left to choose. The recording suggests an answer for 2 of them.')).toBeInTheDocument()
    for (const radio of within(view()).getAllByRole('radio')) expect(radio).not.toBeChecked()
    await waitFor(() => expect(db.comparisons.find((c) => c.id === 2)?.disagreements.every((d) => d.choice == null)).toBe(true))
  })

  it('asks before an update of a meeting the engine has only read on this PC', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['llm.example.test']))
    const { user, db } = renderApp('#/meetings/10?tab=comparison')
    const meeting = db.meetings.find((m) => m.id === 10)
    if (meeting) meeting.engine = 'openai'
    const here = { engine: 'openai' as const, destination: 'this PC (localhost)' }
    db.summaries = db.summaries.map((s) => (s.meeting_id === 10 ? { ...s, ...here } : s))
    db.comparisons = db.comparisons.map((c) => (c.meeting_id === 10 ? { ...c, ...here } : c))
    await screen.findByRole('region', { name: 'Differences' })
    await user.click(within(view()).getByRole('button', { name: 'Accept suggestions' }))
    const update = within(view()).getByRole('button', { name: 'Update combined summary with your choices' })
    await waitFor(() => expect(update).not.toHaveAttribute('aria-disabled'))
    await user.click(update)
    expect(screen.getByRole('dialog')).toHaveTextContent(/every summary and answer for this meeting was made on this PC\. .* are sent to llm\.example\.test/)
  })

  it('updates the combined summary with the choices once there is something to update', async () => {
    const { user, db } = renderApp('#/meetings/10?tab=comparison')
    await screen.findByRole('region', { name: 'Differences' })
    const update = within(view()).getByRole('button', { name: 'Update combined summary with your choices' })
    expect(update).toHaveAttribute('aria-disabled', 'true')
    expect(update).toHaveAccessibleDescription('Choose an answer for a disagreement first.')
    await user.click(update)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    await user.click(within(view()).getByRole('button', { name: 'Accept suggestions' }))
    await waitFor(() => expect(update).not.toHaveAttribute('aria-disabled'))
    // One is still open: choosing comes first, so the update stays quiet.
    expect(update).not.toHaveClass('primary')
    await user.click(update)
    const ask = screen.getByRole('dialog', { name: 'Update combined summary with your choices' })
    expect(within(ask).getByText(/are sent to Anthropic \(api\.anthropic\.com\) to update it/)).toBeInTheDocument()
    await user.click(within(ask).getByRole('button', { name: 'Update' }))
    expect(await within(view()).findByText('Updating the combined summary with your choices…')).toBeInTheDocument()
    expect(update).toHaveFocus()
    expect(update).toHaveAttribute('aria-disabled', 'true')
    const job = db.jobs.find((j) => j.meeting_id === 10 && j.applies_choices)
    expect(job).toMatchObject({ kind: 'compare', state: 'running' })

    if (job) db.jobStarted.set(job.id, Date.now() - 60_000)
    await waitFor(() => expect(update).toHaveAccessibleDescription('The combined notes already use these choices.'))
    const latest = db.comparisons.at(-1)
    expect(latest?.updated_from).toBe(2)
    expect(latest?.body_markdown).toContain('The pilot runs Four weeks (per the recording).')
    expect(latest?.body_markdown).toContain('(to confirm: after the budget line is agreed on Monday, or next week)')
    // Choices go with the new version; a new choice makes the update possible again.
    await user.click(within(topic('When the board gets the plan')).getByRole('radio', { name: /^You/ }))
    await waitFor(() => expect(update).not.toHaveAttribute('aria-disabled'))
    // Every one chosen and something to update: the update is the next step, and the only primary one.
    expect(update).toHaveClass('primary')
    expect(within(view()).getByRole('button', { name: 'Accept suggestions' })).not.toHaveClass('primary')
  })

  it('offers the update beside the combined summary, and pauses editing while it runs', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['api.anthropic.com']))
    const { user, db } = renderApp('#/meetings/10')
    await openTab(user, /^Combined summary/)
    const notes = await screen.findByRole('region', { name: 'Combined summary' })
    const update = within(notes).getByRole('button', { name: 'Update combined summary with your choices' })
    expect(update).toHaveAccessibleDescription('Choose an answer for a disagreement first.')
    const comparison = db.comparisons.find((c) => c.id === 2)
    const first = comparison?.disagreements[0]
    if (first) first.choice = { kind: 'claim', claim: 0 }
    // As a choice made in another window: the next poll brings it.
    db.revision += 1
    await waitFor(() => expect(update).not.toHaveAttribute('aria-disabled'))
    await user.click(update)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(await screen.findByText('Editing is paused while the combined summary is updated with your choices.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit' })).not.toBeInTheDocument()
  })

  it('filters on one group, keeps in both folded until asked, and disables empty groups', async () => {
    const { user } = renderApp('#/meetings/10?tab=comparison')
    await screen.findByRole('region', { name: 'Differences' })
    const filters = screen.getByRole('group', { name: 'Show' })
    expect(within(filters).getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'true')

    const inBoth = screen.getByRole('button', { name: 'In both (2)', expanded: false })
    expect(screen.getByText('There is a pilot before the rest of the regions.')).not.toBeVisible()
    await user.click(inBoth)
    expect(inBoth).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('There is a pilot before the rest of the regions.')).toBeVisible()
    await user.click(inBoth)

    await user.click(within(filters).getByRole('button', { name: 'Only in one (2)' }))
    expect(within(filters).getByRole('button', { name: 'Only in one (2)' })).toHaveAttribute('aria-pressed', 'true')
    expect(within(filters).getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'false')
    expect(within(view()).getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual(['Only in one 2'])

    await user.click(within(filters).getByRole('button', { name: 'In both (2)' }))
    expect(screen.getByRole('button', { name: 'In both (2)', expanded: true })).toBeInTheDocument()
    expect(screen.getByText('There is a pilot before the rest of the regions.')).toBeVisible()
    expect(screen.queryByRole('heading', { name: /^Disagreements/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Whose notes' })).not.toBeInTheDocument()
  })

  it('says when there are no disagreements, and shows a failed run', async () => {
    renderApp('#/meetings/13?tab=comparison')
    await screen.findByRole('region', { name: 'Differences' })
    expect(within(view()).getByRole('heading', { name: 'Disagreements 0' })).toBeInTheDocument()
    expect(within(view()).getByText('No disagreements found.')).toBeInTheDocument()
    expect(within(screen.getByRole('group', { name: 'Show' })).getByRole('button', { name: 'Disagreements (0)' })).toBeDisabled()
    expect(
      await within(view()).findByText('The comparison could not be written: Ollama is not running at http://127.0.0.1:11434.'),
    ).toBeInTheDocument()
    expect(within(view()).getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })

  it('filters by person when there are more than two notes', async () => {
    const { user } = renderApp('#/meetings/14?tab=comparison')
    await screen.findByRole('region', { name: 'Differences' })
    const people = screen.getByRole('group', { name: 'Whose notes' })
    expect(within(people).getAllByRole('button').map((b) => b.textContent)).toEqual(['Everyone', 'You', 'Colleague A', 'Colleague B'])

    await user.click(within(people).getByRole('button', { name: 'Colleague A' }))
    expect(within(view()).getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual([
      'Disagreements 2',
      'Only in one 2',
      'In both (1)',
    ])
    expect(screen.queryByRole('heading', { name: 'Who runs the interviews' })).not.toBeInTheDocument()
  })
})

describe('templates', () => {
  it('lists the compare template', async () => {
    renderApp('#/settings/templates')
    expect(await screen.findByText('Compare and combine notes')).toBeInTheDocument()
  })
})

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { MOCK_CONNECTION } from '../api/connection'
import type { Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'
import { openNotes } from './openTab'

let stop: (() => void) | null = null

function cleanupAndStop() {
  stop?.()
  stop = null
}

afterEach(() => {
  cleanupAndStop()
  window.location.hash = ''
  localStorage.clear()
  vi.restoreAllMocks()
})

function renderApp(scenario: Scenario = 'default', hash = '#/') {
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
  return { db, server, user: userEvent.setup() }
}

const url = (path: string) => `${MOCK_CONNECTION.baseUrl}${path}`

async function openMore(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: 'More actions' }))
  return screen.getByRole('menu', { name: 'More actions' })
}

async function openExport(user: ReturnType<typeof userEvent.setup>) {
  const menu = await openMore(user)
  await user.click(within(menu).getByRole('menuitem', { name: 'Export' }))
  return screen.getByRole('dialog', { name: 'Export' })
}

/** Exports through the Export dialog once the target can be chosen. */
async function exportTo(user: ReturnType<typeof userEvent.setup>, target: string, contents?: string) {
  const dialog = await openExport(user)
  if (contents) await user.click(within(dialog).getByRole('radio', { name: contents }))
  const radio = await within(dialog).findByRole('radio', { name: target })
  await waitFor(() => expect(radio).toBeEnabled())
  await user.click(radio)
  await user.click(within(dialog).getByRole('button', { name: 'Export' }))
}

describe('copy', () => {
  it('copies the chosen parts with the header, and remembers the choice', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
    const more = await screen.findByRole('button', { name: 'More actions' })
    await user.click(more)
    await user.click(screen.getByRole('menuitem', { name: 'Copy' }))
    const dialog = screen.getByRole('dialog', { name: 'Copy' })
    expect(within(dialog).getByRole('checkbox', { name: 'Summary' })).toHaveFocus()
    await within(dialog).findByText(/^[\d,]+ characters$/)

    await user.click(within(dialog).getByRole('checkbox', { name: 'Transcript' }))
    await user.click(within(dialog).getByRole('checkbox', { name: 'Summary' }))
    const copy = within(dialog).getByRole('button', { name: 'Copy' })
    await waitFor(() => expect(copy).toBeEnabled())
    await user.click(copy)

    await screen.findByText('Copied')
    const text = String(writeText.mock.calls[0]?.[0])
    expect(text).toMatch(/^Below is one meeting exported/)
    expect(text).toContain('## My notes')
    expect(text).not.toContain('## Transcript')
    expect(text).not.toContain('## Summary')
    expect(screen.queryByRole('dialog', { name: 'Copy' })).not.toBeInTheDocument()
    expect(more).toHaveFocus()

    await user.click(more)
    await user.click(screen.getByRole('menuitem', { name: 'Copy' }))
    const again = screen.getByRole('dialog', { name: 'Copy' })
    expect(within(again).getByRole('checkbox', { name: 'Transcript' })).not.toBeChecked()
    expect(within(again).getByRole('checkbox', { name: 'My notes' })).toBeChecked()
  })

  it('saves typed notes before counting, and says when a long text may be too long to paste', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (!meeting) throw new Error('no meeting')
    meeting.segments = Array.from({ length: 900 }, (_, i) => ({
      id: 10_000 + i,
      start_ms: i * 4000,
      end_ms: i * 4000 + 3000,
      text: 'A long stretch of talk about the release plan and the open questions.',
      track: 'system' as const,
      speaker: 'others',
    }))
    await openNotes(user)
    const editor = await screen.findByRole('textbox', { name: 'Your notes' })
    await user.type(editor, 'Typed just now')
    await user.click(await screen.findByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Copy' }))
    const dialog = screen.getByRole('dialog', { name: 'Copy' })
    await within(dialog).findByText(/This is long\..*Leave out the transcript/)
    expect(meeting.note).toContain('Typed just now')

    await user.click(within(dialog).getByRole('checkbox', { name: 'Transcript' }))
    await waitFor(() => expect(within(dialog).queryByText(/This is long/)).not.toBeInTheDocument())
  })

  it('cannot copy with no part chosen, and marks a chosen part that is empty', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (meeting) meeting.note = ''
    await openMore(user)
    await user.click(screen.getByRole('menuitem', { name: 'Copy' }))
    const dialog = screen.getByRole('dialog', { name: 'Copy' })
    await within(dialog).findByText('Nothing here yet')
    for (const name of ['Summary', 'My notes', 'Transcript']) {
      await user.click(within(dialog).getByRole('checkbox', { name }))
    }
    expect(within(dialog).getByText('Choose at least one part.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Copy' })).toBeDisabled()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'More actions' })).toHaveFocus()
  })

  it('closes the copy popover when the menu opens again', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    await openMore(user)
    await user.click(screen.getByRole('menuitem', { name: 'Copy' }))
    expect(screen.getByRole('dialog', { name: 'Copy' })).toBeInTheDocument()
    await openMore(user)
    expect(screen.queryByRole('dialog', { name: 'Copy' })).not.toBeInTheDocument()
  })

  it('copies nothing when the typed notes cannot be saved', async () => {
    const { user, server } = renderApp('default', '#/meetings/1')
    server.use(http.put(url('/meetings/:id/note'), () => HttpResponse.json({ detail: 'disk full' }, { status: 503 })))
    const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
    await openNotes(user)
    await user.type(await screen.findByRole('textbox', { name: 'Your notes' }), ' more')
    await openMore(user)
    await user.click(screen.getByRole('menuitem', { name: 'Copy' }))
    const dialog = screen.getByRole('dialog', { name: 'Copy' })
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(/^Notes not saved, so nothing can be copied/)
    expect(within(dialog).getByRole('button', { name: 'Copy' })).toBeDisabled()
    expect(writeText).not.toHaveBeenCalled()
  })

  it('offers nothing to copy for a meeting with nothing in it yet', async () => {
    const { user, db } = renderApp('default', '#/meetings/7')
    const meeting = db.meetings.find((m) => m.id === 7)
    if (!meeting) throw new Error('no meeting')
    meeting.note = ''
    meeting.segments = []
    const menu = await openMore(user)
    const item = within(menu).getByRole('menuitem', { name: /^Copy(?! recording)/ })
    expect(item).toHaveAttribute('aria-disabled', 'true')
    expect(item).toHaveTextContent('Nothing to copy yet')
  })
})

describe('save and send', () => {
  it('saves a Markdown file and shows its path in the status text', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    await exportTo(user, 'Markdown file')
    const path = await screen.findByText(/^C:\\Users\\you\\Documents\\AfterWords\\.+ Weekly sync- release planning\.md$/)
    const status = path.closest('[title]')
    expect(status).toHaveTextContent(/^Saved to/)
    expect(status).toHaveAttribute('title', `Saved to ${path.textContent}`)
    expect(db.exported.size).toBe(1)
    // In the bar's status text, not in a toast.
    expect(screen.queryAllByRole('status').some((el) => el.textContent.includes('Saved to'))).toBe(false)
  })

  it('exports the full summary without the transcript, or the contents chosen, and keeps both choices', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const dialog = await openExport(user)
    expect(within(dialog).getByRole('radio', { name: 'Full summary' })).toBeChecked()
    await user.keyboard('{Escape}')
    await exportTo(user, 'Markdown file')
    await screen.findByText(/Weekly sync- release planning\.md$/)
    expect(db.exportedParts).toEqual(['summary'])

    await exportTo(user, 'Word file', 'Executive summary')
    await screen.findByText(/Weekly sync- release planning \(executive summary\)\.docx$/)
    expect(db.exportedParts).toEqual(['executive'])
    expect(localStorage.getItem('meetingnotes.exportContents')).toBe('executive')
    const again = await openExport(user)
    expect(within(again).getByRole('radio', { name: 'Executive summary' })).toBeChecked()
    expect(within(again).getByRole('radio', { name: 'Word file' })).toBeChecked()
  })

  it('saves a Word file beside the Markdown file', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    await exportTo(user, 'Word file')
    const path = await screen.findByText(/^C:\\Users\\you\\Documents\\AfterWords\\.+ Weekly sync- release planning\.docx$/)
    expect(path.closest('[title]')).toHaveTextContent(/^Saved to/)
    expect(db.exported.size).toBe(1)
  })

  it('offers Obsidian once a vault is set, and says why when the folder is gone', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    const dialog = await openExport(user)
    expect(await within(dialog).findByRole('radio', { name: 'Logseq' })).toBeInTheDocument()
    expect(within(dialog).queryByRole('radio', { name: 'Obsidian' })).not.toBeInTheDocument()
    await user.keyboard('{Escape}')
    cleanupAndStop()

    const second = renderApp('default', '#/meetings/1')
    second.db.settings.obsidian_vault_dir = 'D:\\Vault'
    await exportTo(second.user, 'Obsidian')
    await screen.findByText(/^Sent to Obsidian:/)
    expect(screen.getByText(/^D:\\Vault\\Meetings\\.+\.md$/)).toBeInTheDocument()
    await exportTo(second.user, 'Obsidian')
    await screen.findByText(/^Updated in Obsidian:/)
    cleanupAndStop()

    const third = renderApp('default', '#/meetings/1')
    third.db.settings.obsidian_vault_dir = 'D:\\missing'
    const blocked = within(await openExport(third.user)).getByRole('radio', { name: 'Obsidian' })
    await waitFor(() => expect(blocked).toBeDisabled())
    expect(blocked).toHaveAccessibleDescription(/The Obsidian vault folder does not exist/)
    expect(db.exported.size).toBe(0)
  })

  it('prints the meeting as its own page and takes the page away afterwards', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const print = vi.fn()
    vi.stubGlobal('print', print)
    await exportTo(user, 'Print or PDF')
    await waitFor(() => expect(print).toHaveBeenCalledTimes(1))
    const sheet = document.querySelector('.print-sheet')
    expect(sheet).toHaveTextContent('Weekly sync: release planning')
    expect(sheet?.parentElement).toBe(document.body)
    // Without afterprint the sheet stays, and printing again still opens the dialog.
    await exportTo(user, 'Print or PDF')
    await waitFor(() => expect(print).toHaveBeenCalledTimes(2))
    window.dispatchEvent(new Event('afterprint'))
    await waitFor(() => expect(document.querySelector('.print-sheet')).not.toBeInTheDocument())
    vi.unstubAllGlobals()
  })

  it('does not export a meeting that is still being processed', async () => {
    const { user, db } = renderApp('default', '#/meetings/7')
    const menu = await openMore(user)
    const item = within(menu).getByRole('menuitem', { name: /^Export/ })
    await waitFor(() => expect(item).toHaveTextContent('Still being processed'))
    expect(item).toHaveAttribute('aria-disabled', 'true')
    expect(db.exported.size).toBe(0)
  })

  it('exports nothing when the typed notes cannot be saved', async () => {
    const { user, db, server } = renderApp('default', '#/meetings/1')
    server.use(http.put(url('/meetings/:id/note'), () => HttpResponse.json({ detail: 'disk full' }, { status: 503 })))
    await openNotes(user)
    await user.type(await screen.findByRole('textbox', { name: 'Your notes' }), ' more')
    await exportTo(user, 'Markdown file')
    expect(await screen.findByText(/^Notes not saved, so nothing was exported/)).toBeInTheDocument()
    expect(db.exported.size).toBe(0)
  })

  it('shows why a file could not be saved', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    db.exportFailure = { status: 503, detail: 'The export could not be written (PermissionError).' }
    await exportTo(user, 'Markdown file')
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Export failed: The export could not be written (PermissionError).',
    )
  })

  it('keeps Logseq unavailable until the folder is set', async () => {
    const { user } = renderApp('default', '#/meetings/1')
    const radio = await within(await openExport(user)).findByRole('radio', { name: 'Logseq' })
    await waitFor(() => expect(radio).toBeDisabled())
    expect(radio).toHaveAccessibleDescription('Set the Logseq folder in Settings')
  })

  it('sends to Logseq once the folder is set, and says when it updated the page', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    db.settings.logseq_graph_dir = 'D:\\Notes\\graph'
    await exportTo(user, 'Logseq')
    await screen.findByText(/^\d{4}-\d{2}-\d{2} Weekly sync- release planning$/)
    expect(screen.getByText(/^Sent to Logseq:/)).toBeInTheDocument()
    await exportTo(user, 'Logseq')
    await screen.findByText(/^Updated in Logseq:/)
  })

  it('sends to the chosen Logseq database graph, and shows why when another graph is open', async () => {
    const { user, db } = renderApp('default', '#/meetings/1')
    db.logseqDb = { chosen: 'Demo', open: 'Other', token: true, running: true }
    const dialog = await openExport(user)
    await within(dialog).findByRole('radio', { name: 'Logseq graph "Demo"' })
    // No graph folder is set, so the folder export is not offered beside it.
    expect(within(dialog).queryByRole('radio', { name: 'Logseq' })).not.toBeInTheDocument()
    await user.keyboard('{Escape}')
    await exportTo(user, 'Logseq graph "Demo"')
    expect(await screen.findByRole('alert')).toHaveTextContent('The graph "Other" is open in Logseq')
    db.logseqDb.open = 'Demo'
    await exportTo(user, 'Logseq graph "Demo"')
    await screen.findByText(/^Sent to Logseq graph "Demo":/)
    await exportTo(user, 'Logseq graph "Demo"')
    await screen.findByText(/^Updated in Logseq graph "Demo":/)
  })
})

describe('export settings', () => {
  it('sets up a Logseq database graph: token, then the open graph', async () => {
    const { user, db } = renderApp('default', '#/settings/export')
    const section = await screen.findByRole('region', { name: 'Export' })
    expect(within(section).queryByLabelText('Logseq API token')).not.toBeInTheDocument()
    await user.selectOptions(within(section).getByRole('combobox', { name: 'Kind of graph' }), 'db')
    await within(section).findByText(/^Logseq did not answer\. .* The app asks at http:\/\/127\.0\.0\.1:12315\/api\.$/)
    db.logseqDb.running = true
    db.logseqDb.open = 'Demo'
    await user.click(within(section).getByRole('button', { name: 'Check again' }))
    await within(section).findByText('Logseq answers. Save the token of its API server below.')

    const token = within(section).getByLabelText('Logseq API token')
    await user.type(token, 'not a token')
    await user.click(within(section).getByRole('button', { name: 'Save token' }))
    expect(await within(section).findByRole('alert')).toHaveTextContent('That does not look like a Logseq API token.')
    await user.clear(token)
    await user.type(token, 'invented-token-123')
    await user.click(within(section).getByRole('button', { name: 'Save token' }))
    await within(section).findByText('Connected. Choose the graph that exports may write to.')
    expect(token).toHaveValue('')

    await user.click(within(section).getByRole('button', { name: 'Use the open graph "Demo"' }))
    await within(section).findByText('Ready: the graph "Demo" is open in Logseq.')
    expect(db.logseqDb.chosen).toBe('Demo')
    expect(within(section).getByLabelText('Graph to export to')).toHaveValue('Demo')

    await user.click(within(section).getByRole('button', { name: 'Remove token' }))
    await waitFor(() => expect(db.logseqDb.token).toBe(false))
  })

  it('saves the folders, shows the default and a folder that is not a graph, and keeps one kind of graph', async () => {
    const { user, db } = renderApp('default', '#/settings/export')
    const section = await screen.findByRole('region', { name: 'Export' })
    const files = within(section).getByRole('textbox', { name: 'Usual folder' })
    const kind = within(section).getByRole('combobox', { name: 'Kind of graph' })
    expect(kind).toHaveValue('none')
    await user.selectOptions(kind, 'files')
    await waitFor(() => expect(files).toHaveAttribute('placeholder', 'C:\\Users\\you\\Documents\\AfterWords'))
    const logseq = within(section).getByRole('textbox', { name: 'Graph folder' })
    await user.type(logseq, 'D:\\not-a-graph')
    await user.tab()
    await waitFor(() => expect(db.settings.logseq_graph_dir).toBe('D:\\not-a-graph'))
    await within(section).findByText(/does not look like a graph/)
    await user.selectOptions(kind, 'db')
    await waitFor(() => expect(db.settings.logseq_graph_dir).toBe(''))
    expect(within(section).queryByRole('textbox', { name: 'Graph folder' })).not.toBeInTheDocument()
  })

  it('saves the Obsidian vault folder and says when it does not exist', async () => {
    const { user, db } = renderApp('default', '#/settings/export')
    const section = await screen.findByRole('region', { name: 'Export' })
    await user.type(within(section).getByRole('textbox', { name: 'Vault folder' }), 'D:\\missing')
    await user.tab()
    await waitFor(() => expect(db.settings.obsidian_vault_dir).toBe('D:\\missing'))
    await within(section).findByText('The Obsidian vault folder does not exist.')
  })

  it('saves what goes to Logseq', async () => {
    const { user, db } = renderApp('default', '#/settings/export')
    const section = await screen.findByRole('region', { name: 'Export' })
    await user.selectOptions(within(section).getByRole('combobox', { name: 'Kind of graph' }), 'files')
    const choice = await within(section).findByRole('combobox', { name: 'What is sent' })
    expect(choice).toHaveValue('summary')
    await user.selectOptions(choice, 'executive')
    await waitFor(() => expect(db.settings.logseq_content).toBe('executive'))
  })

  it('exports several meetings by tag and shows the result', async () => {
    const { user, db } = renderApp('default', '#/settings/export')
    const section = await screen.findByRole('region', { name: 'Export' })
    const button = within(section).getByRole('button', { name: 'Export' })
    expect(button).toBeDisabled()
    expect(within(section).getByText(/^Each file holds the summary\. Notes, yours and from others, are only used for a meeting that has no summary/)).toBeInTheDocument()
    const team = db.tags.find((t) => t.name === 'Team')
    if (!team) throw new Error('no tag')
    await waitFor(() => expect(within(section).getByRole('option', { name: 'Team' })).toBeInTheDocument())
    await user.selectOptions(within(section).getByRole('combobox', { name: 'Tag' }), String(team.id))
    await user.click(button)
    const tagged = db.meetings.filter((m) => m.tagIds.includes(team.id))
    const busy = tagged.filter((m) => m.status !== 'done' && m.status !== 'failed').length
    const done = tagged.length - busy
    await within(section).findByText(
      new RegExp(`^Exported ${done} meetings? to C:\\\\Users\\\\you\\\\Documents\\\\AfterWords`),
    )
  })

  it('exports every finished meeting in the dates', async () => {
    const { user, db } = renderApp('default', '#/settings/export')
    const section = await screen.findByRole('region', { name: 'Export' })
    expect(within(section).queryByRole('combobox', { name: 'Space' })).not.toBeInTheDocument()
    await user.type(within(section).getByLabelText('From'), '2000-01-01')
    await user.click(within(section).getByRole('button', { name: 'Export' }))
    const finished = db.meetings.filter((m) => m.status === 'done' || m.status === 'failed').length
    await within(section).findByText(new RegExp(`^Exported ${finished} meetings to .+AfterWords[:.]`))
  })

  it('checks the dates and the Logseq folder before exporting several meetings', async () => {
    const { user } = renderApp('default', '#/settings/export')
    const section = await screen.findByRole('region', { name: 'Export' })
    const from = within(section).getByLabelText('From')
    const to = within(section).getByLabelText('To')
    await user.type(from, '2026-03-10')
    await user.type(to, '2026-03-01')
    expect(within(section).getByText('The end date is before the start date')).toBeInTheDocument()
    await user.clear(to)
    await user.selectOptions(within(section).getByRole('combobox', { name: 'Export to' }), 'logseq')
    await within(section).findByText('Set the Logseq folder in Settings')
    expect(within(section).getByRole('button', { name: 'Export' })).toBeDisabled()
  })

  it('shows why several meetings were not exported', async () => {
    const { user, db } = renderApp('default', '#/settings/export')
    db.exportFailure = { status: 503, detail: 'The export could not be written (PermissionError).' }
    const section = await screen.findByRole('region', { name: 'Export' })
    await user.type(within(section).getByLabelText('From'), '2020-01-01')
    await user.click(within(section).getByRole('button', { name: 'Export' }))
    await within(section).findByText('Not exported: The export could not be written (PermissionError).')
  })
})

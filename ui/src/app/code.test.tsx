import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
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
  vi.restoreAllMocks()
})

function renderApp(hash: string, prepare?: (db: ReturnType<typeof createMockServer>['db']) => void) {
  const { server, db } = createMockServer('default')
  db.settings.code_tab = true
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
  return { db, user: userEvent.setup() }
}

async function codeSection() {
  return screen.findByRole('region', { name: 'Code' })
}

function row(section: HTMLElement, name: string) {
  const list = within(section).getByRole('list', { name: 'Linked folders' })
  const item = within(list)
    .getAllByRole('listitem')
    .find((li) => within(li).queryByText(name, { exact: true }))
  if (!item) throw new Error(`no row for ${name}`)
  return item
}

describe('code folders in settings', () => {
  it('lists each folder with its state in words and its counts', async () => {
    renderApp('#/settings/code')
    const section = await codeSection()
    expect(await within(section).findByText('C:\\code\\release-tools')).toBeInTheDocument()
    expect(within(row(section, 'release-tools')).getByText('Indexed.')).toBeInTheDocument()
    expect(within(row(section, 'release-tools')).getByText(/^412 files, 2,318 symbols, last indexed/)).toBeInTheDocument()
    expect(within(row(section, 'notes-sync')).getByText('Indexing: 42% of the files gone through.')).toBeInTheDocument()
    expect(within(row(section, 'notes-sync')).getByRole('progressbar', { name: 'Indexing notes-sync' })).toHaveAttribute('aria-valuenow', '42')
    expect(within(row(section, 'legacy-export')).getByText('The folder is not there. The last index is kept.')).toBeInTheDocument()
    expect(within(row(section, 'home-budget')).getByText('Indexing failed (PermissionError).')).toBeInTheDocument()
    expect(within(section).getByText(/The index stays on this PC\./)).toBeInTheDocument()
  })

  it('links a pasted folder, which starts indexing', async () => {
    const { user, db } = renderApp('#/settings/code')
    const section = await codeSection()
    const folder = within(section).getByRole('textbox', { name: 'Folder' })
    await user.click(folder)
    await user.paste('"C:\\code\\parser-lab"')
    await user.click(within(section).getByRole('button', { name: 'Link folder' }))

    const added = await within(section).findByText('parser-lab')
    expect(within(added.closest('li') ?? section).getByText(/^Indexing the folder/)).toBeInTheDocument()
    expect(db.repos.at(-1)).toMatchObject({ path: 'C:\\code\\parser-lab', name: 'parser-lab' })
    expect(folder).toHaveValue('')
    expect(within(section).getByRole('status')).toHaveTextContent('Indexing parser-lab.')
  })

  it('shows why the service refused a folder next to the field', async () => {
    const { user, db } = renderApp('#/settings/code')
    const section = await codeSection()
    const folder = within(section).getByRole('textbox', { name: 'Folder' })
    await user.type(folder, 'C:\\code\\release-tools')
    await user.click(within(section).getByRole('button', { name: 'Link folder' }))
    expect(await within(section).findByText('This folder is linked already.')).toBeInTheDocument()
    expect(folder).toHaveAttribute('aria-invalid', 'true')
    expect(folder).toHaveAccessibleDescription('This folder is linked already.')

    await user.clear(folder)
    await user.type(folder, 'code\\relative')
    expect(folder).not.toHaveAttribute('aria-invalid')
    await user.click(within(section).getByRole('button', { name: 'Link folder' }))
    expect(
      await within(section).findByText('Must be a full path to a folder on this PC, not a relative or network path.'),
    ).toBeInTheDocument()
    expect(db.repos).toHaveLength(4)
  })

  it('removes a folder after a confirm, and puts focus on the heading', async () => {
    const { user, db } = renderApp('#/settings/code')
    const section = await codeSection()
    const remove = await within(section).findByRole('button', { name: 'Remove release-tools' })
    await user.click(remove)
    const dialog = screen.getByRole('dialog', { name: 'Remove release-tools?' })
    expect(within(dialog).getByText(/Only the index and its matches are removed\. The folder and its files stay/)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(remove).toHaveFocus()

    await user.click(remove)
    await user.click(within(screen.getByRole('dialog', { name: 'Remove release-tools?' })).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(within(section).queryByText('release-tools')).not.toBeInTheDocument())
    expect(within(section).getByRole('heading', { name: 'Code' })).toHaveFocus()
    expect(db.repos.map((r) => r.name)).not.toContain('release-tools')
    expect(within(section).getByRole('status')).toHaveTextContent('release-tools removed. The folder itself was not touched.')
  })

  it('indexes again and follows the state until it is ready', async () => {
    const { user, db } = renderApp('#/settings/code', (d) => {
      d.indexMs = 300
    })
    const section = await codeSection()
    const button = await within(section).findByRole('button', { name: 'Index again: home-budget' })
    await user.click(button)
    const item = row(section, 'home-budget')
    expect(await within(item).findByText(/^Indexing the folder/)).toBeInTheDocument()
    expect(button).toHaveAttribute('aria-disabled', 'true')
    expect(await within(item).findByText('Indexed.')).toBeInTheDocument()
    expect(within(item).getByText(/^64 files, 301 symbols/)).toBeInTheDocument()
    expect(within(section).getByRole('status')).toHaveTextContent(/home-budget is indexed: 64 files, 301 symbols\./)
    expect(db.repos.find((r) => r.name === 'home-budget')?.index_state).toBe('ready')
  })
})

async function whereInCode() {
  fireEvent.click(await screen.findByRole('tab', { name: 'Code' }))
  return screen.findByRole('region', { name: 'Where in the code' })
}

describe('where in the code on a meeting', () => {
  it('lists the matches under each topic', async () => {
    renderApp('#/meetings/1')
    const section = await whereInCode()
    expect(within(section).getByRole('heading', { name: 'Write the migration checklist', level: 3 })).toBeInTheDocument()
    expect(within(section).getByText('migrate_notes')).toBeInTheDocument()
    expect(within(section).getByText('src/migrate/notes.py:42')).toBeInTheDocument()
    expect(within(section).getAllByText('release-tools').length).toBeGreaterThan(0)
    expect(within(section).queryByText(/has changed/)).not.toBeInTheDocument()
  })

  it('keeps the Code tab when nothing matched, and says so', async () => {
    renderApp('#/meetings/6')
    fireEvent.click(await screen.findByRole('tab', { name: 'Code' }))
    expect(await screen.findByText('Nothing in the linked folders matches the topics of this summary.')).toBeInTheDocument()
  })

  it('hides the matches when no folder is linked', async () => {
    renderApp('#/meetings/1', (db) => {
      db.repos = []
    })
    await screen.findByRole('heading', { name: 'Decisions' })
    await new Promise((resolve) => setTimeout(resolve, 200))
    expect(screen.queryByText('Where in the code')).not.toBeInTheDocument()
  })

  it('offers Look again when the matches are stale, and says when nothing is found', async () => {
    const { user, db } = renderApp('#/meetings/4')
    const section = await whereInCode()
    expect(within(section).getByText('The summary or the code has changed.')).toBeInTheDocument()
    expect(within(section).getByText('RecordingBar')).toBeInTheDocument()

    const stored = db.codeMatches.get(4)
    if (stored) stored.topics = []
    await user.click(within(section).getByRole('button', { name: 'Look again' }))
    expect(await within(section).findByText('Nothing in the linked folders matches the topics of this summary.')).toBeInTheDocument()
    expect(within(section).queryByText('The summary or the code has changed.')).not.toBeInTheDocument()
    await waitFor(() => expect(within(section).getByRole('heading', { name: 'Where in the code' })).toHaveFocus())
    expect(db.codeMatches.get(4)?.stale).toBe(false)
  })

  it('keeps Look again when a stale run found nothing', async () => {
    renderApp('#/meetings/4', (db) => {
      const stored = db.codeMatches.get(4)
      if (stored) stored.topics = []
    })
    const section = await whereInCode()
    expect(within(section).getByText('The summary or the code has changed.')).toBeInTheDocument()
    expect(within(section).getByRole('button', { name: 'Look again' })).toBeInTheDocument()
    expect(within(section).queryByText(/^Nothing in the linked folders/)).not.toBeInTheDocument()
  })

  it('offers Look in the code when the matches were never made', async () => {
    const { user, db } = renderApp('#/meetings/10')
    const section = await whereInCode()
    expect(within(section).getByText('Not looked up in the code yet.')).toBeInTheDocument()
    expect(within(section).queryByRole('listitem')).not.toBeInTheDocument()

    await user.click(within(section).getByRole('button', { name: 'Look in the code' }))
    expect(await within(section).findByText('Nothing in the linked folders matches the topics of this summary.')).toBeInTheDocument()
    expect(within(section).queryByText('Not looked up in the code yet.')).not.toBeInTheDocument()
    await waitFor(() => expect(within(section).getByRole('heading', { name: 'Where in the code' })).toHaveFocus())
    expect(db.codeMatches.has(10)).toBe(true)
  })

  it('copies the relative path with its line', async () => {
    const { user } = renderApp('#/meetings/1')
    const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
    const section = await whereInCode()
    await user.click(within(section).getByRole('button', { name: 'Copy path src/migrate/notes.py:42' }))
    expect(writeText).toHaveBeenCalledWith('src/migrate/notes.py:42')
    expect(await screen.findByText('Path copied')).toBeInTheDocument()
  })
})

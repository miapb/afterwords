import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { RecoveryGate } from '../features/restore/RecoveryGate'
import type { Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

const shell = vi.hoisted(() => ({ desktop: false, restart: vi.fn(() => Promise.resolve(undefined)) }))

vi.mock('../shell/shell', async (original) => ({
  ...(await original()),
  canRestartService: () => shell.desktop,
  restartToRestore: shell.restart,
}))

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  shell.desktop = false
  shell.restart.mockClear()
  window.location.hash = ''
  localStorage.clear()
})

type Db = ReturnType<typeof createMockServer>['db']

function renderApp(scenario: Scenario, prepare?: (db: Db) => void, hash = '#/settings/backup') {
  const { server, db } = createMockServer(scenario)
  db.restore.runMs = 300
  prepare?.(db)
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  window.location.hash = hash
  const client = createQueryClient()
  const view = render(
    <Providers client={client}>
      <RecoveryGate>
        <App />
      </RecoveryGate>
    </Providers>,
  )
  stop = () => {
    view.unmount()
    client.clear()
    server.close()
  }
  return { db, user: userEvent.setup() }
}

const section = () => screen.findByRole('region', { name: 'Backup' })
const restoreButtons = (s: HTMLElement) => within(s).findAllByRole('button', { name: /^Restore / })
const firstButton = async (s: HTMLElement) => {
  const [button] = await restoreButtons(s)
  if (!button) throw new Error('nothing to restore')
  return button
}

describe('restore in settings', () => {
  it('lists the newest five and the rest on request', async () => {
    const { user } = renderApp('default')
    const s = await section()
    expect(await restoreButtons(s)).toHaveLength(5)
    expect(within(s).getAllByText(/meetings, settings and audio/)).toHaveLength(1)
    await user.click(within(s).getByRole('button', { name: 'Show all 6' }))
    // The button is gone, so the keyboard goes on at the first one that came.
    expect(within(s).getAllByRole('listitem')[5]).toHaveFocus()
    expect(await restoreButtons(s)).toHaveLength(6)
  })

  it('asks first, then prepares the restore and starts the service again once', async () => {
    shell.desktop = true
    const { db, user } = renderApp('default')
    await user.click(await firstButton(await section()))
    const dialog = await screen.findByRole('dialog', { name: /^Restore .*\?$/ })
    expect(dialog).toHaveTextContent('kept for 30 days, so you can undo this')
    expect(db.restore.running).toBeNull()

    await user.click(within(dialog).getByRole('button', { name: 'Restore' }))
    expect(await within(dialog).findByRole('progressbar', { name: 'Restore progress' })).toBeInTheDocument()
    await waitFor(() => expect(shell.restart).toHaveBeenCalledOnce())
    expect(within(dialog).queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument()
  })

  it('says why a backup cannot be used, and nothing is restarted', async () => {
    shell.desktop = true
    const { user } = renderApp('default', (db) => {
      db.restore.failNext = 'This backup cannot be used: audio/1/mic.wav is missing.'
    })
    await user.click(await firstButton(await section()))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Restore' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('audio/1/mic.wav is missing')
    await user.click(within(dialog).getByRole('button', { name: 'Close' }))
    expect(shell.restart).not.toHaveBeenCalled()
  })

  it('goes on after a click outside the dialog', async () => {
    const { db, user } = renderApp('default', (d) => {
      d.restore.runMs = 60_000
    })
    await user.click(await firstButton(await section()))
    const dialog = await screen.findByRole('dialog', { name: /^Restore .*\?$/ })
    dialog.getBoundingClientRect = () => new DOMRect(200, 200, 400, 300)
    await user.click(within(dialog).getByRole('button', { name: 'Restore' }))
    await within(dialog).findByRole('progressbar', { name: 'Restore progress' })
    fireEvent.mouseDown(dialog, { clientX: 20, clientY: 20 })
    fireEvent.click(dialog, { clientX: 20, clientY: 20 })
    expect(dialog).toHaveAttribute('open')
    expect(db.restore.running).not.toBeNull()
  })

  it('can be cancelled while it copies', async () => {
    const { db, user } = renderApp('default', (d) => {
      d.restore.runMs = 60_000
    })
    await user.click(await firstButton(await section()))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Restore' }))
    await within(dialog).findByRole('progressbar')
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(db.restore.running).toBeNull())
    expect(await restoreButtons(await section())).toHaveLength(5)
  })

  it('stops when typed notes cannot be saved, unless told to go on', async () => {
    const { db, user } = renderApp('default')
    await user.click(await firstButton(await section()))
    window.meetingNotes = { flushNotes: () => Promise.resolve(false) }
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Restore' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Some of your text could not be saved')
    expect(db.restore.running).toBeNull()
    await user.click(within(dialog).getByRole('button', { name: 'Restore anyway' }))
    await waitFor(() => expect(db.restore.running).not.toBeNull())
  })

  it('saves typed notes before it finishes a restore whose dialog was closed', async () => {
    shell.desktop = true
    const { user } = renderApp('default', (db) => {
      db.restore.running = { startedAt: 0, bytesTotal: 0 }
    })
    const s = await section()
    const finish = await within(s).findByRole('button', { name: 'Finish the restore' })
    window.meetingNotes = { flushNotes: () => Promise.resolve(false) }
    await user.click(finish)
    expect(await within(s).findByRole('alert')).toHaveTextContent('Some of your text could not be saved')
    expect(shell.restart).not.toHaveBeenCalled()
    await user.click(within(s).getByRole('button', { name: 'Restore anyway' }))
    await waitFor(() => expect(shell.restart).toHaveBeenCalledOnce())
  })

  it('offers an undo and says that the delete rule was turned off', async () => {
    const { user } = renderApp('restored')
    const s = await section()
    expect(await within(s).findByText(/The rule that deletes old meetings was turned off/)).toBeInTheDocument()
    expect(within(s).getByText(/changed where new summaries go: Example service \(api\.example\.com\)/)).toBeInTheDocument()
    await user.click(within(s).getByRole('button', { name: 'Undo the restore' }))
    expect(await screen.findByRole('dialog', { name: /^Restore / })).toBeInTheDocument()
  })

  it('says nothing of the summary service when the restore did not change it', async () => {
    renderApp('restored', (db) => {
      if (db.restore.last) db.restore.last.now_sent_to = null
    })
    const s = await section()
    expect(await within(s).findByRole('button', { name: 'Undo the restore' })).toBeInTheDocument()
    expect(within(s).queryByText(/where new summaries go/)).not.toBeInTheDocument()
  })
})

describe('a damaged database', () => {
  it('shows the copies instead of the app', async () => {
    shell.desktop = true
    const { user } = renderApp('damaged', undefined, '')
    expect(await screen.findByRole('heading', { name: 'Your meetings could not be opened' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Backup' })).not.toBeInTheDocument()
    await user.click(await firstButton(screen.getByRole('main')))
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('What is left of the damaged data is kept for 30 days.')
    await user.click(within(dialog).getByRole('button', { name: 'Restore' }))
    await waitFor(() => expect(shell.restart).toHaveBeenCalledOnce())
  })

  it('can start without meetings when there is no copy', async () => {
    shell.desktop = true
    const { user } = renderApp('nocopies', undefined, '')
    expect(await screen.findByText('No usable copy was found yet.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Start without meetings' }))
    const dialog = await screen.findByRole('dialog', { name: 'Start without meetings?' })
    await user.click(within(dialog).getByRole('button', { name: 'Start without meetings' }))
    await waitFor(() => expect(shell.restart).toHaveBeenCalledOnce())
  })

  it('can cancel a restore that is ready, and then choose again', async () => {
    const { user } = renderApp(
      'damaged',
      (db) => {
        db.restore.running = { startedAt: 0, bytesTotal: 0 }
      },
      '',
    )
    expect(await screen.findByText(/Start the service again to finish it/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Cancel the restore' }))
    expect(await restoreButtons(screen.getByRole('main'))).toHaveLength(5)
  })

  it('offers the copy from before a test version when a newer version changed the database', async () => {
    shell.desktop = true
    const { user } = renderApp(
      'damaged',
      (db) => {
        db.restore.reason = 'newer'
        const [first] = db.restore.items
        if (first) db.restore.items = [{ ...first, kind: 'before_test' }]
      },
      '',
    )
    expect(await screen.findByRole('heading', { name: 'Your meetings need a newer AfterWords' })).toBeInTheDocument()
    const main = screen.getByRole('main')
    expect(main).toHaveTextContent('install the newer version again')
    expect(main).toHaveTextContent('Copy from before the first test version')
    // The newer version can still open the meetings, so nothing here offers to go on without them.
    expect(screen.queryByRole('button', { name: 'Start without meetings' })).not.toBeInTheDocument()
    await user.click(await firstButton(main))
    expect(await screen.findByRole('dialog')).toHaveTextContent('What you had in the newer version is kept for 30 days.')
  })

  it('says why the last restore did not work', async () => {
    renderApp(
      'damaged',
      (db) => {
        db.restore.lastFailure = { at: '2026-12-22T10:00:00Z', error: 'Another program is using a file.' }
      },
      '',
    )
    expect(await screen.findByRole('alert')).toHaveTextContent('Another program is using a file.')
  })

  it('points to the copies when the damage is found while the app runs', async () => {
    const { user } = renderApp(
      'default',
      (db) => {
        db.restore.damaged = true
      },
      '',
    )
    expect(await screen.findByText('Your meetings file is damaged')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Restore a copy' }))
    expect(await section()).toBeInTheDocument()
  })
})

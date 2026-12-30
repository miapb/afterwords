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

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

function renderSettings(
  scenario: Scenario,
  prepare?: (db: ReturnType<typeof createMockServer>['db']) => void,
  hash = '#/settings/backup',
) {
  const { server, db } = createMockServer(scenario)
  db.backup.runMs = 600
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
  return { db, client, server, user: userEvent.setup() }
}

const section = () => screen.findByRole('region', { name: 'Backup' })
const backUpNow = (s: HTMLElement) => within(s).getByRole('button', { name: /^(Back up now|Backing up…)$/ })

describe('backup in settings', () => {
  it('says when nothing was backed up yet and why the button waits', async () => {
    renderSettings('nobackup')
    const s = await section()
    expect(await within(s).findByText('Never backed up.')).toBeInTheDocument()
    expect(within(s).getByText('Choose a folder for backups first.')).toBeInTheDocument()
    expect(backUpNow(s)).toHaveAttribute('aria-disabled', 'true')
    expect(within(s).getByText(/AfterWords also copies its database/)).toHaveTextContent(
      'C:\\Users\\you\\AppData\\Local\\MeetingNotes\\backups',
    )
  })

  it('shows the last backup with its folder and size', async () => {
    renderSettings('default')
    const s = await section()
    expect(await within(s).findByText(/AfterWords backup /)).toHaveTextContent(/^D:\\Backups\\AfterWords backup/)
    expect(within(s).getByText(/1\.7 GB in 214 files\./)).toBeInTheDocument()
    expect(within(s).getByRole('textbox', { name: 'Backup folder' })).toHaveValue('D:\\Backups')
  })

  it('refuses a relative folder and one inside the data folder in plain words', async () => {
    const { db, user } = renderSettings('nobackup')
    const s = await section()
    const field = await within(s).findByRole('textbox', { name: 'Backup folder' })

    await user.type(field, 'Backups')
    await user.tab()
    expect(await within(s).findByRole('alert')).toHaveTextContent("Write the folder's full path, such as D:\\Backups.")

    await user.clear(field)
    await user.type(field, 'C:\\Users\\you\\AppData\\Local\\MeetingNotes\\copies')
    await user.tab()
    expect(await within(s).findByRole('alert')).toHaveTextContent("inside the app's own data folder")
    expect(db.backup.folder).toBe('')
  })

  it('keeps a chosen folder and says when its drive is not there', async () => {
    const { db, user } = renderSettings('nobackup')
    const s = await section()
    const field = await within(s).findByRole('textbox', { name: 'Backup folder' })
    await user.type(field, '"E:\\unplugged"')
    await user.tab()
    expect(await within(s).findByText(/does not exist\. Connect its drive/)).toBeInTheDocument()
    expect(field).toHaveValue('E:\\unplugged')
    expect(db.backup.folder).toBe('E:\\unplugged')
    expect(backUpNow(s)).toHaveAttribute('aria-disabled', 'true')
  })

  it('follows a folder changed elsewhere while the field is not being edited', async () => {
    const { db, client } = renderSettings('default')
    const s = await section()
    const field = await within(s).findByRole('textbox', { name: 'Backup folder' })
    db.backup.folder = 'E:\\Elsewhere'
    await client.invalidateQueries()
    await waitFor(() => expect(field).toHaveValue('E:\\Elsewhere'))
  })

  it('keeps the folder when the field is emptied, and removes it only when asked', async () => {
    const { db, user } = renderSettings('default')
    const s = await section()
    const field = await within(s).findByRole('textbox', { name: 'Backup folder' })
    await user.clear(field)
    await user.tab()
    expect(field).toHaveValue('D:\\Backups')
    expect(db.backup.folder).toBe('D:\\Backups')

    await user.click(within(s).getByRole('button', { name: 'Remove folder' }))
    await waitFor(() => expect(field).toHaveValue(''))
    expect(db.backup.folder).toBe('')
    expect(within(s).getByRole('status')).toHaveTextContent('Backup folder removed.')
    expect(within(s).getByRole('heading', { name: 'Backup' })).toHaveFocus()
    expect(within(s).queryByRole('button', { name: 'Remove folder' })).not.toBeInTheDocument()
  })

  it('backs up with live progress, announces only the start and the end, and keeps focus', async () => {
    const { db, user } = renderSettings('nobackup', (d) => {
      d.backup.folder = 'D:\\Backups'
      d.backup.runMs = 2500
    })
    const s = await section()
    const button = await within(s).findByRole('button', { name: 'Back up now' })
    const status = within(s).getByRole('status')
    await user.click(button)

    expect(await within(s).findByRole('progressbar', { name: 'Backup progress' })).toBeInTheDocument()
    expect(status).toHaveTextContent('Backup started.')
    expect(backUpNow(s)).toHaveAttribute('aria-disabled', 'true')
    await waitFor(() => expect(within(s).getByText(/ of /)).toBeInTheDocument())
    expect(status).toHaveTextContent('Backup started.')

    await waitFor(() => expect(status).toHaveTextContent(/^Backup finished: /))
    expect(within(s).queryByRole('progressbar')).not.toBeInTheDocument()
    expect(within(s).queryByText('Never backed up.')).not.toBeInTheDocument()
    expect(backUpNow(s)).toHaveFocus()
    expect(backUpNow(s)).not.toHaveAttribute('aria-disabled', 'true')
    expect(db.backup.last).not.toBeNull()
  })

  it('says why a run failed, and keeps the last good backup in view', async () => {
    const { user } = renderSettings('default', (d) => {
      d.backup.failNext = 'The backup stopped: the disk is full. Nothing was kept from this run.'
    })
    const s = await section()
    await user.click(await within(s).findByRole('button', { name: 'Back up now' }))
    const status = within(s).getByRole('status')
    await waitFor(() => expect(status).toHaveTextContent(/^The backup failed\. The backup stopped: the disk is full/))
    expect(within(s).getByText(/^The last backup failed\./)).toBeInTheDocument()
    expect(within(s).getByText(/1\.7 GB in 214 files\./)).toBeInTheDocument()
  })

  it('shows a run that is already going when the page opens', async () => {
    renderSettings('backuprunning', (d) => {
      d.backup.runMs = 10 * 60_000
    })
    const s = await section()
    expect(await within(s).findByRole('progressbar', { name: 'Backup progress' })).toBeInTheDocument()
    expect(within(s).getByRole('button', { name: 'Backing up…' })).toHaveAttribute('aria-disabled', 'true')
    expect(within(s).getByRole('status')).toBeEmptyDOMElement()
  })
})

describe('scheduled backups', () => {
  it('are weekly by default and can be set to daily or off', async () => {
    const { db, user } = renderSettings('default')
    const s = await section()
    const schedule = await within(s).findByRole('combobox', { name: 'Back up automatically' })
    expect(schedule).toHaveValue('7')
    expect(within(s).getByText(/^Next backup: /)).toHaveTextContent('backups you make with Back up now are never removed')
    await user.selectOptions(schedule, '1')
    await waitFor(() => expect(db.backup.everyDays).toBe(1))
    await user.selectOptions(schedule, '0')
    expect(await within(s).findByText('Backups are made only when you press Back up now.')).toBeInTheDocument()
    expect(db.backup.everyDays).toBe(0)
  })
})

describe('backup reminder', () => {
  const reminder = () => screen.findByRole('region', { name: 'Back up your meetings' })

  it('shows after 7 days without a backup and starts one', async () => {
    const { db, user } = renderSettings('backupold', undefined, '')
    const r = await reminder()
    expect(within(r).getByText('Your meetings were last backed up 9 days ago.')).toBeInTheDocument()
    await user.click(within(r).getByRole('button', { name: 'Back up now' }))
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Back up your meetings' })).not.toBeInTheDocument())
    expect(db.backup.running).not.toBeNull()
  })

  it('has an x that hides it until tomorrow', async () => {
    const { user } = renderSettings('backupold', undefined, '')
    const r = await reminder()
    await user.click(within(r).getByRole('button', { name: 'Hide until tomorrow' }))
    expect(screen.queryByRole('region', { name: 'Back up your meetings' })).not.toBeInTheDocument()
    expect(Number(localStorage.getItem('meetingnotes.backupReminderSnoozedUntil'))).toBeGreaterThan(Date.now())
  })

  it('asks for a folder when none is chosen', async () => {
    const { user } = renderSettings('nobackup', undefined, '')
    const r = await reminder()
    expect(within(r).getByText('Your meetings have never been backed up.')).toBeInTheDocument()
    await user.click(within(r).getByRole('button', { name: 'Choose a backup folder' }))
    expect(await section()).toBeInTheDocument()
  })

  it('is quiet, and red only when backups fail', async () => {
    const { db, client } = renderSettings('backupold', undefined, '')
    expect(await reminder()).not.toHaveClass('failed')
    db.backup.lastFailure = { at: new Date().toISOString(), error: 'The backup stopped: the disk is full.' }
    await client.invalidateQueries({ queryKey: ['backup'] })
    const failed = await screen.findByRole('region', { name: 'The last backup failed' })
    expect(failed).toHaveClass('failed')
    expect(within(failed).getByText('The backup stopped: the disk is full.')).toBeInTheDocument()
  })

  it('says that a backup could not start', async () => {
    const { user, server } = renderSettings('backupold', undefined, '')
    server.use(http.post(`${MOCK_CONNECTION.baseUrl}/backup`, () => HttpResponse.json({ detail: 'A backup runs already.' }, { status: 409 })))
    await user.click(within(await reminder()).getByRole('button', { name: 'Back up now' }))
    const failed = await screen.findByRole('region', { name: 'The backup could not start' })
    expect(failed).toHaveClass('failed')
    expect(within(failed).getByRole('alert')).toHaveTextContent('A backup runs already.')
  })

  it('stays away after a recent backup', async () => {
    const { client } = renderSettings('default', undefined, '')
    await waitFor(() => expect(client.getQueryData(['backup'])).toBeDefined())
    expect(screen.queryByRole('region', { name: 'Back up your meetings' })).not.toBeInTheDocument()
  })
})

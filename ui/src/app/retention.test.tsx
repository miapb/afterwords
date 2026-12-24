import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import type { MockDb, Scenario } from '../mocks/data'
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

function renderApp(scenario: Scenario, hash: string, prepare?: (db: MockDb) => void) {
  const { server, db } = createMockServer(scenario)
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

const section = () => screen.findByRole('region', { name: 'Old meetings' })
const meetingList = () => screen.getByRole('region', { name: /(?<!(?:Latest|Earlier) )meetings$/i })

describe('old meetings in settings', () => {
  it('shows the count before saving and the last run', async () => {
    renderApp('retention', '#/settings/old-meetings')
    const s = await section()
    expect(within(s).getByRole('checkbox', { name: 'Archive old meetings' })).toBeChecked()
    expect(within(s).getByRole('checkbox', { name: 'Delete old meetings' })).not.toBeChecked()
    expect(await within(s).findByText('1 meeting is older than 365 days and would be archived.')).toBeInTheDocument()
    expect(within(s).getByText(/^Last run .*: 1 archived, 0 deleted\.$/)).toBeInTheDocument()
  })

  it('asks to confirm turning delete on, repeating the number, and saves only then', async () => {
    const { db, user } = renderApp('retention', '#/settings/old-meetings')
    const s = await section()
    await user.click(within(s).getByRole('checkbox', { name: 'Delete old meetings' }))
    const confirm = await within(s).findByRole('group', { name: 'Confirm deleting old meetings' })
    expect(
      await within(confirm).findByText(/^1 meeting is older than 730 days and would be deleted\. They are deleted at the next run/),
    ).toBeInTheDocument()
    expect(db.settings.delete_after_days).toBeNull()

    await user.click(within(confirm).getByRole('button', { name: 'Delete 1 meeting' }))
    await waitFor(() => expect(db.settings.delete_after_days).toBe(730))
    expect(within(s).queryByRole('group', { name: 'Confirm deleting old meetings' })).not.toBeInTheDocument()
  })

  it('asks again for deleting sooner, not for later; cancel puts the saved days back', async () => {
    const { db, user } = renderApp('retention', '#/settings/old-meetings', (d) => {
      d.settings = { ...d.settings, delete_after_days: 730 }
    })
    const s = await section()
    const days = within(s).getByRole('spinbutton', { name: 'Delete after (days)' })

    await user.clear(days)
    await user.type(days, '900')
    await user.tab()
    await waitFor(() => expect(db.settings.delete_after_days).toBe(900))

    await user.clear(days)
    await user.type(days, '450')
    await user.tab()
    const confirm = await within(s).findByRole('group', { name: 'Confirm deleting old meetings' })
    expect(await within(confirm).findByText(/^2 meetings are older than 450 days/)).toBeInTheDocument()
    expect(db.settings.delete_after_days).toBe(900)

    await user.click(within(confirm).getByRole('button', { name: 'Cancel' }))
    expect(days).toHaveValue(900)
    expect(within(s).queryByRole('group', { name: 'Confirm deleting old meetings' })).not.toBeInTheDocument()
  })

  it('refuses delete days not after archive days with a plain sentence', async () => {
    const { db, user } = renderApp('retention', '#/settings/old-meetings')
    const s = await section()
    await user.click(within(s).getByRole('checkbox', { name: 'Delete old meetings' }))
    const days = within(s).getByRole('spinbutton', { name: 'Delete after (days)' })
    await user.clear(days)
    await user.type(days, '300')
    await user.tab()
    expect(within(s).getByRole('alert')).toHaveTextContent(
      'Delete must be set to more days than archive, so meetings are archived before they are deleted. Not saved.',
    )
    expect(within(s).queryByRole('group', { name: 'Confirm deleting old meetings' })).not.toBeInTheDocument()
    expect(db.settings.delete_after_days).toBeNull()
  })

  it('turns the archive rule off at once', async () => {
    const { db, user } = renderApp('retention', '#/settings/old-meetings')
    const s = await section()
    await user.click(within(s).getByRole('checkbox', { name: 'Archive old meetings' }))
    await waitFor(() => expect(db.settings.archive_after_days).toBeNull())
  })
})

describe('archive and keep', () => {
  it('offers no way to protect a meeting, but releases one protected earlier', async () => {
    const { db, user } = renderApp('retention', '#/meetings/1', (db) => {
      const meeting = db.meetings.find((m) => m.id === 1)
      if (meeting) meeting.keep = true
    })
    await screen.findByRole('heading', { name: 'Weekly sync: release planning', level: 1 })
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    expect(screen.getByRole('menuitem', { name: /^Archive/ })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: /^Keep forever/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('menuitem', { name: /^Allow archiving and deleting/ }))
    await waitFor(() => expect(db.meetings.find((m) => m.id === 1)?.keep).toBe(false))
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    expect(screen.queryByRole('menuitem', { name: /^Allow archiving/ })).not.toBeInTheDocument()
  })

  it('archives a meeting from its menu, and the Archived filter finds it', async () => {
    const { db, user } = renderApp('default', '#/meetings/1')
    await screen.findByRole('heading', { name: 'Weekly sync: release planning', level: 1 })
    const list = meetingList()
    expect(within(list).getByRole('button', { name: /Weekly sync: release planning/ })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: /^Archive/ }))
    await waitFor(() => expect(db.meetings.find((m) => m.id === 1)?.archived_at).not.toBeNull())
    await waitFor(() => expect(within(list).queryByRole('button', { name: /Weekly sync: release planning/ })).not.toBeInTheDocument())
    const details = screen.getByRole('article', { name: 'Weekly sync: release planning' })
    expect(within(details).getByText('Archived')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /^Meetings shown/ }))
    await user.click(screen.getByRole('menuitemradio', { name: 'Archived' }))
    expect(screen.getByText('Archived meetings', { selector: 'span' })).toBeInTheDocument()
    const shown = await within(meetingList()).findByRole('button', { name: /Weekly sync: release planning/ })
    expect(shown).toBeInTheDocument()
    expect(meetingList().querySelectorAll('button[data-meeting]')).toHaveLength(1)

    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: /^Unarchive/ }))
    await waitFor(() => expect(db.meetings.find((m) => m.id === 1)?.unarchived_at).toBeTruthy())
    expect(await within(meetingList()).findByText('No archived meetings.')).toBeInTheDocument()
  })

  it('leaves archived meetings out of search until asked', async () => {
    const { user } = renderApp('retention', '#/?q=zebra', (db) => {
      const old = db.meetings.find((m) => m.id === 20)
      if (old) old.note = 'zebra crossing by the office'
    })
    expect(await screen.findByText('No meetings match “zebra”.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Also search archived meetings' }))
    const results = await screen.findByRole('list', { name: 'Search results' })
    expect(within(results).getByText('Budget review 2025')).toBeInTheDocument()
    expect(within(results).getByText('Archived')).toBeInTheDocument()
  })

  it('leaves open action items of archived meetings out of the count', async () => {
    const { db } = renderApp('default', '#/')
    const entry = await screen.findByRole('button', { name: /^Action items/ })
    const before = await waitFor(() => {
      const count = Number(/\d+/.exec(entry.textContent)?.[0])
      expect(count).toBeGreaterThan(0)
      return count
    })
    const withItems = db.actionItems.find((i) => !i.done)?.meeting_id
    const open = db.actionItems.filter((i) => !i.done && i.meeting_id === withItems).length
    const meeting = db.meetings.find((m) => m.id === withItems)
    if (meeting) meeting.archived_at = new Date().toISOString()
    db.revision += 1
    await waitFor(() => expect(entry).toHaveTextContent(String(before - open)))
  })

  it('says how many are archived when that is why the list is empty, not the first-run text', async () => {
    const { user } = renderApp('default', '#/', (db) => {
      for (const m of db.meetings) m.archived_at = new Date().toISOString()
    })
    const count = await within(meetingList()).findByText(/^\d+ archived meetings\. Archived meetings are not in this list\.$/)
    expect(count).toBeInTheDocument()
    expect(screen.queryByText(/Your meetings will appear here/)).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Start' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Show archived meetings' }))
    expect(screen.getByText('Archived meetings', { selector: 'span' })).toBeInTheDocument()
    expect(await within(meetingList()).findByRole('button', { name: /Weekly sync: release planning/ })).toBeInTheDocument()
  })
})

describe('a run held back', () => {
  it('says the clock looks wrong', async () => {
    renderApp('retention', '#/settings/old-meetings', (db) => {
      db.retentionRuns.push({ ran_at: new Date().toISOString(), outcome: 'skipped_clock', archived: 0, deleted: 0, reason: null })
    })
    const s = await section()
    expect(await within(s).findByText(/nothing was changed, because the PC's clock looks wrong\. Check the date and time/)).toBeInTheDocument()
    expect(within(s).queryByRole('button', { name: /now…$/ })).not.toBeInTheDocument()
  })

  it('deletes the held-back meetings once the number is confirmed', async () => {
    const { db, user } = renderApp('retention', '#/settings/old-meetings', (d) => {
      d.settings = { ...d.settings, delete_after_days: 730 }
      d.retentionRuns.push({
        ran_at: new Date(Date.now() - 3_600_000).toISOString(),
        outcome: 'skipped_too_many',
        archived: 0,
        deleted: 0,
        reason: null,
        would_delete: 1,
        meeting_count: 1,
      })
    })
    const s = await section()
    expect(await within(s).findByText(/nothing deleted, because the delete rule would delete 1 of 1 meetings/)).toBeInTheDocument()
    await user.click(within(s).getByRole('button', { name: 'Delete 1 meeting now…' }))
    const confirm = within(s).getByRole('group', { name: 'Confirm deleting many meetings' })
    expect(confirm).toHaveTextContent('1 meeting is older than 730 days and would be deleted. That is 1 of 1 meetings.')
    expect(db.meetings.some((m) => m.id === 23)).toBe(true)
    await user.click(within(confirm).getByRole('button', { name: 'Delete 1 meeting' }))
    expect(await within(s).findByText(/^Last run .*: \d+ archived, 1 deleted\.$/)).toBeInTheDocument()
    expect(db.meetings.some((m) => m.id === 23)).toBe(false)
  })
})

describe('against an older service', () => {
  it('shows no archive controls', async () => {
    const { user } = renderApp('default', '#/meetings/1', (db) => {
      db.noRetention = true
    })
    await screen.findByRole('heading', { name: 'Weekly sync: release planning', level: 1 })
    expect(screen.queryByRole('button', { name: /^Meetings shown: / })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    expect(screen.queryByRole('menuitem', { name: /^Archive/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: /^Keep forever/ })).not.toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /^Delete/ })).toBeInTheDocument()

    window.location.hash = '#/settings/old-meetings'
    await screen.findByRole('region', { name: 'Audio retention' })
    expect(screen.queryByRole('region', { name: 'Old meetings' })).not.toBeInTheDocument()
  })
})

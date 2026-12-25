import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { CLOUD_HOSTS_KEY, CODE_CLOUD_HOSTS_KEY } from '../lib/cloudHosts'
import { referencePath } from '../lib/codeInsights'
import { DEFAULT_CODE_PROMPT, type MockCodeInsight } from '../mocks/data'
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

const CLAUDE = 'Ask Claude (API key)?'
const WRITE = 'Write code insights'

async function codeSection() {
  fireEvent.click(await screen.findByRole('tab', { name: 'Code' }))
  return screen.findByRole('region', { name: 'Where in the code' })
}

function stored(db: ReturnType<typeof createMockServer>['db'], meetingId: number) {
  return db.codeInsights.filter((v) => v.meeting_id === meetingId)
}

const failed = (rest: Partial<MockCodeInsight>): MockCodeInsight => ({
  id: 7,
  meeting_id: 1,
  job_id: null,
  summary_id: null,
  state: 'failed',
  job_state: null,
  body_markdown: null,
  nothing_found: false,
  partial: false,
  files: [],
  referenced: [],
  summary_changed: false,
  note: null,
  error: 'Ollama error.',
  engine: null,
  asked_engine: null,
  model: null,
  engine_display_name: null,
  destination: null,
  created_at: '2026-12-03T09:00:00Z',
  finished_at: null,
  ...rest,
})

describe('code insights on a meeting', () => {
  it('shows the latest version, with links only to files that were sent', async () => {
    const { user } = renderApp('#/meetings/1')
    const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
    const section = await codeSection()
    const insights = await within(section).findByRole('region', { name: 'Code insights' })
    expect(within(insights).getByText('Written from 1 file')).toBeInTheDocument()
    // Named in the answer but never sent: plain code, no link.
    expect(within(insights).getByText('src/migrate/notes.py').closest('button')).toBeNull()
    await user.click(within(insights).getByRole('button', { name: 'Copy path docs/migration/checklist.md:1' }))
    expect(writeText).toHaveBeenCalledWith('docs/migration/checklist.md:1')
    expect(await screen.findByText('Path copied')).toBeInTheDocument()
  })

  it('asks before code goes to the cloud, even for a host accepted for meeting text', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['api.anthropic.com']))
    const { user, db } = renderApp('#/meetings/1')
    const section = await codeSection()
    await user.click(await within(section).findByRole('button', { name: WRITE }))
    const notice = screen.getByRole('dialog', { name: CLAUDE })
    expect(within(notice).getByText(/^The summary, its topics and code snippets from the linked folders are sent to .+\. The transcript and your notes are not sent. Obvious secrets are left out by pattern, which cannot catch them all: with a cloud engine, do not link a repo that has secrets in its code\.$/)).toBeInTheDocument()
    await user.click(within(notice).getByRole('button', { name: 'Cancel' }))
    expect(stored(db, 1)).toHaveLength(1)
    expect(within(section).getByRole('button', { name: WRITE })).toHaveFocus()

    await user.click(within(section).getByRole('button', { name: WRITE }))
    await user.click(within(screen.getByRole('dialog', { name: CLAUDE })).getByRole('button', { name: 'Continue' }))
    expect(localStorage.getItem(CODE_CLOUD_HOSTS_KEY)).toBe(JSON.stringify(['api.anthropic.com']))
    expect(await within(section).findByText('Writing code insights…')).toBeInTheDocument()
    expect(within(section).getByRole('button', { name: WRITE })).toHaveAttribute('aria-disabled', 'true')
    const job = db.jobs.find((j) => j.meeting_id === 1 && j.kind === 'code_insights')
    expect(job).toMatchObject({ engine: 'claude_api', progress_known: false })

    // Finish at once instead of waiting for the mock's answer.
    if (job) db.jobStarted.set(job.id, Date.now() - 60_000)
    expect(await within(section).findByRole('button', { name: 'Show earlier versions (1)' })).toBeInTheDocument()
    expect(within(section).getByRole('button', { name: /^Copy path docs\/migration\/checklist\.md:/ })).toBeInTheDocument()
    await waitFor(() => expect(within(section).getByRole('button', { name: WRITE })).not.toHaveAttribute('aria-disabled'))

    // Accepted for code now: no second question.
    await user.click(within(section).getByRole('button', { name: WRITE }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('writes with the engine the notice named, even if the meeting changed engine meanwhile', async () => {
    const { user, db } = renderApp('#/meetings/1')
    const section = await codeSection()
    await user.click(await within(section).findByRole('button', { name: WRITE }))
    const notice = screen.getByRole('dialog', { name: CLAUDE })
    const meeting = db.meetings.find((m) => m.id === 1)
    if (meeting) meeting.engine = 'ollama'
    await user.click(within(notice).getByRole('button', { name: 'Continue' }))
    await waitFor(() => expect(db.jobs.find((j) => j.meeting_id === 1 && j.kind === 'code_insights')).toMatchObject({ engine: 'claude_api' }))
  })

  it('shows what a version could not send', async () => {
    const { db } = renderApp('#/meetings/1', (db) => {
      const newest = db.codeInsights.find((v) => v.meeting_id === 1)
      if (newest) newest.note = 'One matched file was not sent: ignored, moved or not safe to read.'
    })
    const section = await codeSection()
    expect(await within(section).findByText('One matched file was not sent: ignored, moved or not safe to read.')).toBeInTheDocument()
    expect(stored(db, 1)).toHaveLength(1)
  })

  it('writes at once with an engine on this PC', async () => {
    const { user, db } = renderApp('#/meetings/1', (db) => {
      const meeting = db.meetings.find((m) => m.id === 1)
      if (meeting) meeting.engine = 'ollama'
    })
    const section = await codeSection()
    await user.click(await within(section).findByRole('button', { name: WRITE }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(within(section).queryByText(/are sent to/)).not.toBeInTheDocument()
    await waitFor(() => expect(stored(db, 1)).toHaveLength(2))
  })

  it('has no button and says so quietly when no match is strong enough', async () => {
    const { db } = renderApp('#/meetings/4')
    const section = await codeSection()
    expect(await within(section).findByText('No match is strong enough to write code insights from.')).toBeInTheDocument()
    expect(within(section).queryByRole('button', { name: WRITE })).not.toBeInTheDocument()
    expect(db.jobs.some((j) => j.kind === 'code_insights')).toBe(false)
  })

  it('says why the button cannot be used now', async () => {
    renderApp('#/meetings/1', (db) => {
      const meeting = db.meetings.find((m) => m.id === 1)
      if (meeting) meeting.status = 'queued'
    })
    const section = await codeSection()
    const button = await within(section).findByRole('button', { name: WRITE })
    expect(button).toHaveAttribute('aria-disabled', 'true')
    expect(within(section).getByText('The meeting can get code insights once processing is done.')).toBeInTheDocument()
    expect(button).toHaveAccessibleDescription('The meeting can get code insights once processing is done.')
  })

  it('retries a failed version and deletes a version', async () => {
    localStorage.setItem(CODE_CLOUD_HOSTS_KEY, JSON.stringify(['api.anthropic.com']))
    const { user, db } = renderApp('#/meetings/1', (db) => {
      db.codeInsights.push(failed({}))
    })
    const section = await codeSection()
    expect(await within(section).findByText('Ollama error.')).toBeInTheDocument()
    await user.click(within(section).getByRole('button', { name: 'Retry' }))
    expect(await within(section).findByText('Writing code insights…')).toBeInTheDocument()
    expect(db.codeInsights.find((v) => v.id === 7)?.state).toBe('pending')

    await user.click(within(section).getByRole('button', { name: 'Show earlier versions (1)' }))
    // Only the written version can be deleted while the other one is being written.
    await user.click(within(section).getByRole('button', { name: 'Delete these code insights' }))
    await waitFor(() => expect(db.codeInsights.some((v) => v.id === 1)).toBe(false))
  })

  it('shows the matches and nothing more from a service without code insights', async () => {
    renderApp('#/meetings/1', (db) => {
      db.noCodeInsights = true
    })
    const section = await codeSection()
    expect(within(section).getByText('migrate_notes')).toBeInTheDocument()
    await new Promise((resolve) => setTimeout(resolve, 200))
    expect(within(section).queryByRole('button', { name: WRITE })).not.toBeInTheDocument()
    expect(within(section).queryByText('Code insights')).not.toBeInTheDocument()
    expect(within(section).queryByText(/strong enough/)).not.toBeInTheDocument()
  })
})

describe('the code insights template', () => {
  it('can be edited and reset in Settings', async () => {
    const { user, db } = renderApp('#/settings/templates')
    const field = await screen.findByRole('textbox', { name: /^Code insights/ })
    expect(screen.getByText(/the transcript and your notes are never sent/)).toBeInTheDocument()
    expect(field).toHaveValue(DEFAULT_CODE_PROMPT)
    await user.clear(field)
    await user.type(field, 'Short, please.')
    await waitFor(() => expect(db.templates.find((t) => t.kind === 'code_insights')?.prompt).toBe('Short, please.'))
    await user.click(await screen.findByRole('button', { name: 'Reset to default' }))
    await waitFor(() => expect(field).toHaveValue(DEFAULT_CODE_PROMPT))
  })
})

describe('reading file references', () => {
  it.each([
    ['./a/b.py', 'a/b.py'],
    ['a\\b.py', 'a/b.py'],
    ['a/b.py:12', 'a/b.py'],
    ['a/b.py:3-9', 'a/b.py'],
    ['a/b.py#L3-L9', 'a/b.py'],
  ])('%s is %s, as the service reads it', (given, path) => {
    expect(referencePath(given)).toBe(path)
  })
})

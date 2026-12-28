import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { CLOUD_HOSTS_KEY } from '../lib/cloudHosts'
import { createMockServer } from '../mocks/node'
import { unsentQuestions } from '../features/meeting/unsentQuestions'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
  unsentQuestions.clear()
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
  return { db, user: userEvent.setup() }
}

const CLAUDE = 'Ask Claude (API key)?'

// The panel with its thread loaded.
const askView = async () => {
  const view = await screen.findByRole('complementary', { name: 'Ask' })
  await within(view).findByRole('textbox', { name: 'Ask about this meeting' })
  return view
}
const field = () => screen.getByRole('textbox', { name: 'Ask about this meeting' })
const thread = () => screen.getByRole('list', { name: 'Questions and answers' })
// The exchanges only: an answer can hold a list of its own.
const exchanges = () => Array.from(thread().children) as HTMLElement[]
const exchange = (index: number) => {
  const found = exchanges()[index]
  if (!found) throw new Error(`no exchange ${index}`)
  return found
}

describe('ask about a meeting', () => {
  it('opens from the top bar with focus in the field, and closes back to its toggle', async () => {
    const { user } = renderApp('#/meetings/1')
    const toggle = await screen.findByRole('button', { name: 'Ask' })
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    await user.click(toggle)
    await askView()
    expect(window.location.hash).toBe('#/meetings/1?tab=ask')
    await waitFor(() => expect(field()).toHaveFocus())
    expect(toggle).toHaveAttribute('aria-pressed', 'true')
    await user.click(toggle)
    await waitFor(() => expect(screen.queryByRole('complementary', { name: 'Ask' })).not.toBeInTheDocument())
    expect(toggle).toHaveFocus()
    expect(screen.getByRole('region', { name: 'Summary' })).toBeInTheDocument()
  })

  it('closes on a click on the page beside it, and keeps a question that was not sent', async () => {
    const { user } = renderApp('#/meetings/1')
    await user.click(await screen.findByRole('button', { name: 'Ask' }))
    await askView()
    await user.type(field(), 'Who owns the')
    await user.click(screen.getByRole('region', { name: 'Summary' }))
    await waitFor(() => expect(screen.queryByRole('complementary', { name: 'Ask' })).not.toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: 'Ask' }))
    await askView()
    expect(field()).toHaveValue('Who owns the')
    await user.clear(field())
    expect(unsentQuestions.size).toBe(0)
  })

  it('shows the thread oldest first, who answered, and opens the transcript at a cited line', async () => {
    const { user } = renderApp('#/meetings/1?tab=ask')
    await askView()
    const items = exchanges()
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent('What did we decide about the export dialog?')
    expect(items[1]).toHaveTextContent('And who owns what before the release?')
    // The answer is Markdown, as the summary is.
    expect(within(exchange(1)).getByText('Release page:').tagName).toBe('STRONG')
    expect(items[0]).not.toHaveTextContent(/Answered with/)

    await user.click(within(exchange(0)).getByRole('button', { name: 'Open the transcript at 0:15' }))
    // The transcript takes the panel's place, at the line.
    await waitFor(() => expect(window.location.hash).toMatch(/^#\/meetings\/1\?tab=transcript&line=\d+$/))
    const drawer = await screen.findByRole('complementary', { name: 'Transcript' })
    expect(within(drawer).getByText(/The export dialog is one of the two/).closest('li')).toHaveAttribute('aria-current', 'true')
    expect(screen.queryByRole('complementary', { name: 'Ask' })).not.toBeInTheDocument()
    await waitFor(() => expect(within(drawer).getByRole('button', { name: 'Close the transcript' })).toHaveFocus())
  })

  it('keeps the page on its tab, and gives its place to the transcript when that is asked for', async () => {
    const { user } = renderApp('#/meetings/1?tab=ask')
    await askView()
    expect(screen.getByRole('tab', { name: 'Summary' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('region', { name: 'Summary' })).toBeInTheDocument()
    expect(screen.queryByRole('complementary', { name: 'Transcript' })).not.toBeInTheDocument()
    const transcript = screen.getByRole('button', { name: 'Transcript' })
    expect(transcript).toHaveAttribute('aria-pressed', 'false')

    await user.click(transcript)
    expect(await screen.findByRole('complementary', { name: 'Transcript' })).toBeInTheDocument()
    expect(screen.queryByRole('complementary', { name: 'Ask' })).not.toBeInTheDocument()
    expect(window.location.hash).toBe('#/meetings/1')
  })

  it('over the page, closes on Escape without bringing back the transcript it replaced', async () => {
    // A 1000 px window.
    vi.spyOn(window, 'matchMedia').mockImplementation((query: string) => {
      const max = /max-width: (\d+)px/.exec(query)
      return {
        matches: max ? 1000 <= Number(max[1]) : false,
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      } as unknown as MediaQueryList
    })
    const { user } = renderApp('#/meetings/1?tab=ask')
    await askView()
    await user.click(within(exchange(0)).getByRole('button', { name: 'Open the transcript at 0:15' }))
    await screen.findByRole('complementary', { name: 'Transcript' })
    // As Back does.
    window.location.hash = '#/meetings/1?tab=ask'
    await askView()
    expect(screen.queryByRole('complementary', { name: 'Transcript' })).not.toBeInTheDocument()

    await user.click(field())
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('complementary', { name: 'Ask' })).not.toBeInTheDocument())
    expect(screen.queryByRole('complementary', { name: 'Transcript' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Ask' })).toHaveFocus()
  })

  it('closes when the side menu opens over the page from the keyboard', async () => {
    vi.spyOn(window, 'matchMedia').mockImplementation((query: string) => {
      const max = /max-width: (\d+)px/.exec(query)
      return {
        matches: max ? 760 <= Number(max[1]) : false,
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      } as unknown as MediaQueryList
    })
    const { user } = renderApp('#/meetings/1?tab=ask')
    await askView()
    // A click outside closes the panel by itself.
    screen.getByRole('button', { name: 'Show meetings' }).focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(screen.queryByRole('complementary', { name: 'Ask' })).not.toBeInTheDocument())
    expect(window.location.hash).toBe('#/meetings/1')
    expect(screen.getByRole('searchbox', { name: 'Search meetings' })).toHaveFocus()
  })

  it('offers example questions on an empty thread that fill the field', async () => {
    const { user } = renderApp('#/meetings/4?tab=ask')
    await askView()
    expect(screen.queryByRole('list', { name: 'Questions and answers' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'What was decided?' }))
    expect(field()).toHaveValue('What was decided?')
    expect(field()).toHaveFocus()
  })

  it('asks once before sending to the cloud, then shows the question at once and announces the answer', async () => {
    const { user, db } = renderApp('#/meetings/4?tab=ask')
    await askView()
    await waitFor(() => expect(field()).toHaveFocus())
    await user.type(field(), 'When does the recording bar hide?{Enter}')
    const notice = screen.getByRole('dialog', { name: CLAUDE })
    expect(within(notice).getByText(/The question, the summary and the transcript are sent to Anthropic \(api\.anthropic\.com\) to answer it/)).toBeInTheDocument()
    await user.click(within(notice).getByRole('button', { name: 'Cancel' }))
    expect(db.questions.some((q) => q.meeting_id === 4)).toBe(false)
    expect(field()).toHaveFocus()
    expect(field()).toHaveValue('When does the recording bar hide?')

    await user.keyboard('{Enter}')
    await user.click(within(screen.getByRole('dialog', { name: CLAUDE })).getByRole('button', { name: 'Continue' }))
    expect(localStorage.getItem(CLOUD_HOSTS_KEY)).toBe(JSON.stringify(['api.anthropic.com']))
    const item = await within(await screen.findByRole('list', { name: 'Questions and answers' })).findByText('When does the recording bar hide?')
    const sent = item.closest('li') as HTMLElement
    expect(within(sent).getByRole('status', { name: 'Answering' })).toBeInTheDocument()
    expect(sent).not.toHaveTextContent(/%/)
    expect(field()).toHaveValue('')
    expect(field()).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Send' })).toHaveAttribute('aria-disabled', 'true')
    const job = db.jobs.find((j) => j.meeting_id === 4 && j.kind === 'ask')
    expect(job).toMatchObject({ state: 'running', engine: 'claude_api', progress_known: false })

    // Finish at once instead of waiting for the mock's answer.
    if (job) db.jobStarted.set(job.id, Date.now() - 60_000)
    expect(await within(sent).findByText(/That is the closest the meeting comes/)).toBeInTheDocument()
    expect(within(sent).getByRole('button', { name: /^Open the transcript at / })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByText('Answer ready.')).toBeInTheDocument())
    expect(screen.getByText('Answer ready.').closest('[aria-live="polite"]')).not.toBeNull()
    expect(field()).toHaveFocus()
  })

  it('sends to the engine the notice named, even if the meeting changed engine meanwhile', async () => {
    const { user, db } = renderApp('#/meetings/4?tab=ask')
    await askView()
    await waitFor(() => expect(field()).toHaveFocus())
    await user.type(field(), 'Who owns the list?{Enter}')
    const notice = screen.getByRole('dialog', { name: CLAUDE })
    const meeting = db.meetings.find((m) => m.id === 4)
    if (meeting) meeting.engine = 'ollama'
    await user.click(within(notice).getByRole('button', { name: 'Continue' }))
    await waitFor(() => expect(db.jobs.find((j) => j.meeting_id === 4 && j.kind === 'ask')).toMatchObject({ engine: 'claude_api' }))
  })

  it('does not ask again for a host accepted when comparing', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['api.anthropic.com']))
    const { user, db } = renderApp('#/meetings/4?tab=ask')
    await askView()
    await user.type(field(), 'Who owns the list?{Enter}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(db.questions.some((q) => q.meeting_id === 4 && q.question === 'Who owns the list?')).toBe(true))
  })

  it('asks once more for a meeting the engine has only read on this PC, until the text has left', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['llm.example.test']))
    const { user, db } = renderApp('#/meetings/4?tab=ask')
    const meeting = db.meetings.find((m) => m.id === 4)
    if (meeting) meeting.engine = 'openai'
    db.summaries = db.summaries.map((s) => (s.meeting_id === 4 ? { ...s, engine: 'openai', destination: 'this PC (localhost)' } : s))
    await askView()
    await user.type(field(), 'Who owns the list?{Enter}')
    const notice = await screen.findByRole('dialog', { name: 'Ask llm.example.test?' })
    expect(notice).toHaveTextContent(/every summary and answer for this meeting was made on this PC\. The question, .* are sent to llm\.example\.test/)
    expect(db.questions.some((q) => q.meeting_id === 4)).toBe(false)
    await user.click(within(notice).getByRole('button', { name: 'Continue' }))
    await waitFor(() => expect(db.jobs.some((j) => j.meeting_id === 4 && j.kind === 'ask')).toBe(true))
    const job = db.jobs.find((j) => j.meeting_id === 4 && j.kind === 'ask')
    if (job) db.jobStarted.set(job.id, Date.now() - 60_000)
    await waitFor(() => expect(screen.getByText('Answer ready.')).toBeInTheDocument())
    expect(await screen.findByText('Sent to llm.example.test')).toBeInTheDocument()

    await user.type(field(), 'And the next one?{Enter}')
    await waitFor(() => expect(db.questions.filter((q) => q.meeting_id === 4)).toHaveLength(2))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('makes a new line with Shift+Enter and sends nothing empty', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['api.anthropic.com']))
    const { user, db } = renderApp('#/meetings/4?tab=ask')
    await askView()
    await user.type(field(), '{Enter}')
    await user.type(field(), 'First line{Shift>}{Enter}{/Shift}second line')
    expect(field()).toHaveValue('First line\nsecond line')
    expect(db.questions.some((q) => q.meeting_id === 4)).toBe(false)
    await user.keyboard('{Enter}')
    await waitFor(() => expect(db.questions.find((q) => q.meeting_id === 4)?.question).toBe('First line\nsecond line'))
  })

  it('shows a question being answered, without a percent, and allows no second one meanwhile', async () => {
    const { user, db } = renderApp('#/meetings/6?tab=ask')
    await askView()
    const items = exchanges()
    expect(items.at(-1)).toHaveTextContent('Reading the meeting')
    expect(items.at(-1)).not.toHaveTextContent(/%/)
    expect(screen.getByRole('button', { name: 'Send' })).toHaveAttribute('aria-disabled', 'true')
    await user.type(field(), 'Neste spørsmål{Enter}')
    expect(db.questions.filter((q) => q.meeting_id === 6)).toHaveLength(2)
    expect(field()).toHaveValue('Neste spørsmål')
    expect(screen.queryByText(/answering a question/)).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'More actions' }))
    const remove = screen.getByRole('menuitem', { name: /^Delete/ })
    expect(remove).toHaveAttribute('aria-disabled', 'true')
    expect(remove).toHaveTextContent('Wait until the answer is written')
  })

  it('shows our sentence for a failed answer, and Retry asks again', async () => {
    const { user, db } = renderApp('#/meetings/5?tab=ask')
    await askView()
    const failed = exchange(0)
    expect(within(failed).getByText('Ollama is not running at http://127.0.0.1:11434. Start it and try again.')).toBeInTheDocument()
    await user.click(within(failed).getByRole('button', { name: 'Retry' }))
    expect(await within(failed).findByText('Reading the meeting')).toBeInTheDocument()
    expect(db.questions.find((q) => q.meeting_id === 5)?.state).toBe('pending')
    expect(db.jobs.find((j) => j.meeting_id === 5 && j.kind === 'ask')).toMatchObject({ engine: 'ollama' })
  })

  it('asks before a retry goes to a cloud host not agreed to yet', async () => {
    const { user, db } = renderApp('#/meetings/5?tab=ask')
    const failedJob = db.jobs.find((j) => j.meeting_id === 5 && j.kind === 'ask')
    if (failedJob) failedJob.engine = 'claude_api'
    await askView()
    const failed = exchange(0)
    const retry = within(failed).getByRole('button', { name: 'Retry' })
    await user.click(retry)
    const notice = screen.getByRole('dialog', { name: CLAUDE })
    expect(within(notice).getByText(/are sent to Anthropic \(api\.anthropic\.com\) to answer it/)).toBeInTheDocument()
    await user.click(within(notice).getByRole('button', { name: 'Cancel' }))
    expect(retry).toHaveFocus()
    expect(db.questions.find((q) => q.meeting_id === 5)?.state).toBe('failed')

    await user.click(retry)
    await user.click(within(screen.getByRole('dialog', { name: CLAUDE })).getByRole('button', { name: 'Continue' }))
    expect(await within(failed).findByText('Reading the meeting')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Ask about this meeting' })).toHaveFocus()
    expect(localStorage.getItem(CLOUD_HOSTS_KEY)).toBe(JSON.stringify(['api.anthropic.com']))
    expect(db.jobs.find((j) => j.meeting_id === 5 && j.kind === 'ask')).toMatchObject({ engine: 'claude_api', state: 'running' })
  })

  it('shows one line for what answering does now, with the engine that writes, and how long it has waited', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const { db } = renderApp('#/meetings/6?tab=ask')
    await askView()
    const line = () => within(exchange(exchanges().length - 1)).getByRole('status', { name: 'Answering' })
    expect(line()).toHaveTextContent('Reading the meeting')
    const job = db.jobs.find((j) => j.meeting_id === 6 && j.kind === 'ask' && j.state === 'running')
    if (job) job.progress = 0.1
    db.revision += 1
    await waitFor(() => expect(line()).toHaveTextContent('Claude (API key) is writing the answer'))
    expect(line()).not.toHaveTextContent('Reading the meeting')
    await vi.advanceTimersByTimeAsync(4000)
    expect(line()).toHaveTextContent(/\d+ s$/)
    vi.useRealTimers()
  })

  it('says a question waits while other work runs, and that it is answered once its turn comes', async () => {
    const { db } = renderApp('#/meetings/6?tab=ask')
    const job = db.jobs.find((j) => j.meeting_id === 6 && j.kind === 'ask' && j.state === 'running')
    if (job) job.state = 'queued'
    await askView()
    expect(exchanges().at(-1)).toHaveTextContent('Waiting for other work to finish')
    if (job) job.state = 'running'
    db.revision += 1
    await waitFor(() => expect(exchanges().at(-1)).not.toHaveTextContent('Waiting for other work'))
    expect(exchanges().at(-1)).toHaveTextContent('Reading the meeting')
    // The sidebar keeps the meeting as it is; a question is never its status.
    for (const row of screen.getAllByRole('button', { name: /Arkitekturmøte/ })) {
      expect(row).not.toHaveTextContent(/Answering|Waiting|question/i)
    }
  })

  it('announces a second answer in the same visit too', async () => {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(['api.anthropic.com']))
    const { user, db } = renderApp('#/meetings/4?tab=ask')
    await askView()
    const finish = () => {
      for (const j of db.jobs) if (j.meeting_id === 4 && j.kind === 'ask' && j.state === 'running') db.jobStarted.set(j.id, Date.now() - 60_000)
    }
    const region = () => document.querySelector('[aria-live="polite"]')

    await user.type(field(), 'First?{Enter}')
    await waitFor(() => expect(db.questions.some((q) => q.meeting_id === 4)).toBe(true))
    finish()
    await waitFor(() => expect(region()).toHaveTextContent('Answer ready.'))

    await user.type(field(), 'Second?{Enter}')
    await waitFor(() => expect(region()).toHaveTextContent(/^$/))
    finish()
    await waitFor(() => expect(region()).toHaveTextContent('Answer ready.'))
    expect(exchanges()).toHaveLength(2)
  })

  it('says why a meeting without transcript and notes cannot be asked about', async () => {
    const { user } = renderApp('#/meetings/12?tab=ask')
    await askView()
    expect(screen.getByText('The meeting has no transcript and no notes to answer from.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'What was decided?' })).not.toBeInTheDocument()
    await user.type(field(), 'Anything?{Enter}')
    expect(screen.queryByRole('list', { name: 'Questions and answers' })).not.toBeInTheDocument()
  })

  it('copies an answer as Markdown and deletes a question', async () => {
    const { user, db } = renderApp('#/meetings/1?tab=ask')
    await askView()
    const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
    const second = exchange(1)
    await user.click(within(second).getByRole('button', { name: 'Copy this answer' }))
    expect(writeText).toHaveBeenCalledWith(expect.stringMatching(/^- \*\*Release page:\*\* Speaker 1, by Friday\n/))
    expect(await within(second).findByText('Copied')).toBeInTheDocument()

    const first = exchange(0)
    await user.click(within(first).getByRole('button', { name: 'Delete this question' }))
    await waitFor(() => expect(exchanges()).toHaveLength(1))
    expect(db.questions.filter((q) => q.meeting_id === 1)).toHaveLength(1)
    expect(field()).toBeInTheDocument()
  })
})

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { SUMMARY_DOWNLOAD_MS, type Scenario } from '../mocks/data'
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

function renderApp(scenario: Scenario, hash: string, prepare?: (db: ReturnType<typeof createMockServer>['db']) => unknown) {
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

const DOWNLOAD = 'Download (10 GB)'

describe('the model on this PC in the first-run setup', () => {
  it('is chosen beforehand, and nothing is downloaded before Download is pressed', async () => {
    const { db, user } = renderApp('firstrun', '#/')
    expect(await screen.findByRole('radio', { name: 'On this PC' })).toBeChecked()
    expect(screen.getByRole('heading', { name: 'Summaries on this PC' })).toBeInTheDocument()
    expect(await screen.findByText(/Works best for short, clear meetings.*read those through\.$/)).toBeInTheDocument()
    expect(await screen.findByText(/This disk has 322 GB free\.$/)).toBeInTheDocument()
    const finish = screen.getByRole('button', { name: 'Finish' })
    expect(finish).toHaveAccessibleDescription('Finish is possible once the download has started.')
    expect(db.engines.local.started).toBeNull()
    await user.click(screen.getByRole('button', { name: DOWNLOAD }))
    expect(await screen.findByText(/^Downloading, \d\.\d of 10 GB\. Meanwhile you can use the app/)).toBeInTheDocument()
    expect(db.engines.local.started).not.toBeNull()
  })

  it('can be finished while it downloads', async () => {
    const { db, user } = renderApp('firstrun', '#/')
    await user.click(await screen.findByRole('button', { name: DOWNLOAD }))
    const finish = screen.getByRole('button', { name: 'Finish' })
    await waitFor(() => expect(finish).not.toHaveAttribute('aria-disabled'))
    expect(screen.getByText(/^You can finish now\./)).toBeInTheDocument()
    await user.click(finish)
    expect(await screen.findByRole('heading', { name: 'Welcome to AfterWords' })).toBeInTheDocument()
    expect(db.settings.default_engine).toBe('local')
  })

  it('comes last on a PC that is too small, with the reason and no Download button', async () => {
    renderApp('firstrun', '#/', (db) => {
      db.engines.local.tooSmall = true
    })
    const choices = await screen.findAllByRole('radio')
    const local = screen.getByRole('radio', { name: 'On this PC' })
    expect(choices.at(-1)).toBe(local)
    expect(local).toHaveAccessibleDescription(/needs a PC with 24 GB of memory\. This one has 16 GB\.$/)
    expect(choices[0]).toBeChecked()
    await userEvent.click(local)
    expect(screen.queryByRole('button', { name: /^Download \(/ })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Finish' })).toHaveAttribute('aria-disabled', 'true')
  })

  it('leaves an engine that is ready already as the choice', async () => {
    renderApp('firstrun', '#/', (db) => {
      db.engines.claudeApi = { model: 'claude-sonnet-5-6', keySet: true }
      db.settings = { ...db.settings, default_engine: 'claude_api' }
    })
    expect(await screen.findByRole('radio', { name: 'Claude (API key)' })).toBeChecked()
  })
})

describe('the model on this PC in Settings', () => {
  const open = async (prepare?: Parameters<typeof renderApp>[2]) => {
    const view = renderApp('default', '#/settings/engines', prepare)
    await view.user.selectOptions(await screen.findByRole('combobox', { name: 'Engine' }), 'local')
    return { ...view, card: within(await screen.findByRole('region', { name: 'On this PC' })) }
  }

  it('does not move somebody who has chosen another engine', async () => {
    const { db } = renderApp('default', '#/settings/engines')
    const picker = await screen.findByRole('combobox', { name: 'Engine' })
    expect(picker).not.toHaveValue('local')
    expect(db.settings.default_engine).not.toBe('local')
  })

  it('stops a download and goes on with it, with the keyboard', async () => {
    const { card, user } = await open()
    const download = await card.findByRole('button', { name: DOWNLOAD })
    expect(card.getByRole('button', { name: 'Use On this PC as default' })).toBeDisabled()
    download.focus()
    await user.keyboard('{Enter}')
    const stopButton = await card.findByRole('button', { name: 'Stop' })
    // Its meetings wait for the model, so it can be the default already.
    expect(card.getByRole('button', { name: 'Use On this PC as default' })).toBeEnabled()
    // The button that was pressed is gone; the focus must not be lost with it.
    await waitFor(() => expect(stopButton).toHaveFocus())
    expect(card.getByRole('progressbar', { name: 'Downloading the summary model' })).toBeInTheDocument()
    expect(card.getAllByRole('status').some((s) => s.textContent === 'Downloading.')).toBe(true)
    await user.keyboard('{Enter}')
    const goOn = await card.findByRole('button', { name: 'Go on with the download' })
    await waitFor(() => expect(goOn).toHaveFocus())
    expect(card.getByText(/^\d\.\d of 10 GB is here\./)).toBeInTheDocument()
  })

  it('becomes ready by itself, and can then be tested and removed', async () => {
    const { db, card, user } = await open((d) => {
      d.engines.local.started = Date.now() - SUMMARY_DOWNLOAD_MS + 500
    })
    await card.findByRole('button', { name: 'Stop' })
    card.getByRole('button', { name: 'Stop' }).focus()
    const test = await card.findByRole('button', { name: 'Test' }, { timeout: 4000 })
    // Stop has gone away by itself; the focus must not be lost with it.
    await waitFor(() => expect(test).toHaveFocus())
    await user.click(test)
    expect(await card.findByText(/^Works \(/, undefined, { timeout: 3000 })).toBeInTheDocument()
    expect(await card.findByText('Ready.')).toBeInTheDocument()

    await user.click(card.getByRole('button', { name: 'Remove the model' }))
    const question = within(await screen.findByRole('dialog', { name: 'Remove the model?' }))
    expect(question.getByText(/^Frees 10 GB on this disk\. Your meetings and summaries stay\./)).toBeInTheDocument()
    await user.click(question.getByRole('button', { name: 'Remove' }))
    expect(await card.findByRole('button', { name: DOWNLOAD })).toBeInTheDocument()
    expect(db.engines.local.present).toBe(false)
  })

  it('keeps the focus when what is here of a download is removed', async () => {
    const { card, user } = await open((d) => {
      d.engines.local.done = 4_100_000_000
    })
    await user.click(await card.findByRole('button', { name: 'Remove what is here' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Remove' }))
    const download = await card.findByRole('button', { name: DOWNLOAD })
    await waitFor(() => expect(download).toHaveFocus())
  })

  it('says why it cannot be downloaded now, without a button that would only fail', async () => {
    const problem = 'Not enough free disk space: the download needs 13 GB, and 4 GB is free.'
    const { card } = await open((d) => {
      d.engines.local.problem = problem
    })
    expect(await card.findByText(problem)).toBeInTheDocument()
    expect(card.queryByRole('button', { name: DOWNLOAD })).not.toBeInTheDocument()
  })

  it('says why a download failed and lets it be tried again', async () => {
    const { card } = await open((d) => {
      d.engines.local.error = 'The download failed: the disk is nearly full.'
    })
    expect(await card.findByRole('alert')).toHaveTextContent('The download failed: the disk is nearly full.')
    expect(card.getByRole('button', { name: DOWNLOAD })).toBeInTheDocument()
  })
})

describe('a meeting that waits for the model', () => {
  it('says so in the list and on the page', async () => {
    renderApp('default', '#/meetings/2', (db) => {
      db.engines.local.started = Date.now()
      const job = db.jobs.find((j) => j.meeting_id === 2)
      if (!job) throw new Error('job not found')
      Object.assign(job, { state: 'queued', step: 'summarize', activity: 'waiting_for_model', engine: 'local' })
    })
    expect(await screen.findByText('The summary waits for the model, which is being downloaded')).toBeInTheDocument()
    expect(await screen.findByText(/^The summary is written by itself when the model is downloaded\./)).toBeInTheDocument()
    const list = await screen.findByRole('region', { name: 'All meetings' })
    expect(within(list).getByText('Waits for the model')).toBeInTheDocument()
  })
})

describe('a new recording whose model did not come', () => {
  const failed = (db: ReturnType<typeof createMockServer>['db']) => {
    db.engines.ollamaRunning = true
    const job = db.jobs.find((j) => j.meeting_id === 2)
    const meeting = db.meetings.find((m) => m.id === 2)
    if (!job || !meeting) throw new Error('not found')
    meeting.engine = 'local'
    meeting.status = 'failed'
    Object.assign(job, { kind: 'process', state: 'failed', step: 'summarize', engine: null, error: 'The model is not downloaded yet.' })
    return job
  }

  it('gets its summary from another engine', async () => {
    const { db, user } = renderApp('default', '#/meetings/2', failed)
    const now = () => [db.meetings.find((m) => m.id === 2)?.engine, db.jobs.findLast((j) => j.meeting_id === 2)?.state !== 'failed']
    const status = await screen.findByRole('region', { name: 'Status' })
    expect(status).toHaveTextContent('The model is not downloaded yet.')
    await user.click(within(status).getByRole('button', { name: 'Engine for the new try: On this PC' }))
    await user.click(await screen.findByRole('menuitemradio', { name: /Ollama/ }))
    // Nothing is sent before Retry is pressed.
    expect(now()).toEqual(['local', false])
    await user.click(within(status).getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(now()).toEqual(['ollama', true]))
  })

  it('offers no other engine when the transcript failed', async () => {
    renderApp('default', '#/meetings/2', (db) => Object.assign(failed(db), { step: 'transcribe' }))
    const status = await screen.findByRole('region', { name: 'Status' })
    expect(within(status).getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(within(status).queryByRole('button', { name: /^Engine/ })).not.toBeInTheDocument()
  })
})

describe('the choice of engine in a meeting', () => {
  it.each([
    [false, 'offers to set the model up'],
    [true, 'leaves a model that this PC is too small for out, and does not send people to Settings for it'],
  ])('with a PC that is too small: %s, it %s', async (tooSmall) => {
    const { user } = renderApp('default', '#/meetings/1', (db) => {
      db.engines.ollamaRunning = true
      db.engines.local.tooSmall = tooSmall
      db.engines.claudeApi.keySet = true
      Object.assign(db.engines.openai, { baseUrl: 'https://api.groq.com/openai/v1', name: 'Groq', model: 'openai/gpt-oss-120b', keySet: true })
      const job = db.jobs.find((j) => j.meeting_id === 2)
      if (!job) throw new Error('job not found')
      Object.assign(job, { meeting_id: 1, kind: 'redo', state: 'failed', step: 'summarize', step_index: 3, error: 'The key was refused.' })
    })
    await user.click(await screen.findByRole('button', { name: /^Engine for the new try/ }))
    expect(await screen.findByRole('menuitemradio', { name: /Ollama/ })).toBeInTheDocument()
    expect(screen.queryAllByRole('menuitemradio', { name: /^On this PC/ })).toHaveLength(tooSmall ? 0 : 1)
    expect(screen.queryAllByRole('menuitem', { name: 'Set up engines in Settings' })).toHaveLength(tooSmall ? 0 : 1)
  })
})

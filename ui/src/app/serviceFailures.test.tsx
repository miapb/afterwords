import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { delay, http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { MOCK_CONNECTION } from '../api/connection'
import type { Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'
import { openNotes } from './openTab'

// The UI must not claim to know more than the service told it, and must not lose typed notes.

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

const url = (path: string) => `${MOCK_CONNECTION.baseUrl}${path}`

type Handlers = Parameters<ReturnType<typeof createMockServer>['server']['use']>

function renderApp(scenario: Scenario, hash: string, ...overrides: Handlers) {
  const { server, db } = createMockServer(scenario)
  server.listen({ onUnhandledFrame: 'error' })
  server.use(...overrides)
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
  return { server, db, user: userEvent.setup() }
}

const notes = () => screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Your notes' })

/** Opens another meeting and comes back, so the notes editor is mounted again. */
async function switchAwayAndBack(user: ReturnType<typeof userEvent.setup>) {
  const list = screen.getByRole('region', { name: 'All meetings' })
  await user.click(within(list).getByRole('button', { name: /^Vendor demo/ }))
  await waitFor(() => expect(window.location.hash).toBe('#/meetings/3'))
  await user.click(within(list).getByRole('button', { name: /^Weekly sync/ }))
  await openNotes(user)
  await screen.findByRole('textbox', { name: 'Your notes' })
}

describe('when the service is slow or down', () => {
  it('does not offer a new recording before the service has answered', async () => {
    renderApp('recording', '#/', http.get(url('/events/state'), () => delay('infinite')))
    await screen.findAllByText('Weekly sync: release planning')
    expect(screen.getByText('Connecting to the service…')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'New recording' })).not.toBeInTheDocument()
  })

  it('does not keep showing a live recording once the service stops answering', async () => {
    const { server } = renderApp('recording', '#/')
    const recorder = await screen.findByRole('region', { name: /^Recorder/ })
    await within(recorder).findByRole('button', { name: 'Stop' })
    server.use(http.get(url('/events/state'), () => HttpResponse.error()))
    // Told by the failed question, before the last answer is too old to be trusted (STALE_AFTER_MS).
    await within(recorder).findAllByText(/Recording state unknown/, undefined, { timeout: 3000 })
    expect(recorder).toHaveTextContent('It was recording when last heard from')
    expect(within(recorder).queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument()
  })

  it('reloads the list when the service answers again', async () => {
    const { server, db } = renderApp('default', '#/')
    await screen.findAllByText('Weekly sync: release planning')
    server.use(http.get(url('/events/state'), () => HttpResponse.error()))
    await screen.findAllByText(/Recording state unknown/)
    for (const m of db.meetings) if (m.id === 1) m.title = 'Renamed while the service was away'
    server.resetHandlers()
    await screen.findAllByText('Renamed while the service was away')
  })

  it('does not read everything again after an answer that was only slow', async () => {
    const { server, db } = renderApp('default', '#/')
    // A job that ends is a change too.
    db.jobs = []
    await screen.findAllByText('Weekly sync: release planning')
    const asked: string[] = []
    server.events.on('request:start', ({ request }) => void asked.push(new URL(request.url).pathname))
    // Longer than the window waits for it.
    server.use(http.get(url('/events/state'), () => delay(3500), { once: true }))
    await waitFor(() => expect(asked).toContain('/events/state'), { timeout: 3000 })
    asked.length = 0
    // Two more questions: the slow one has been given up, and the service has answered since.
    await waitFor(() => expect(asked.length).toBeGreaterThanOrEqual(2), { timeout: 8000 })
    await new Promise((resolve) => setTimeout(resolve, 300))
    // Not the short lists for the menu beside New recording: it comes back with the answer, and may ask for them.
    for (const path of ['/meetings', '/action-items', '/decisions/pending', '/tags']) expect(asked).not.toContain(path)

    // What did change is still read.
    for (const meeting of db.meetings) if (meeting.id === 1) meeting.title = 'Renamed after the wait'
    db.revision += 1
    await screen.findAllByText('Renamed after the wait', undefined, { timeout: 3000 })
  }, 20_000)

  it.each([
    ['when the first answer was slow', ['slow'], false],
    ['when it was gone, then slow', ['gone', 'slow'], true],
    ['when it was slow, then gone', ['slow', 'gone'], true],
  ] as const)('reads everything again %s', async (_, answers, connected) => {
    const left: ('slow' | 'gone')[] = [...answers]
    const state = http.get(url('/events/state'), async () => {
      const next = left.shift()
      if (next === 'gone') return HttpResponse.error()
      if (next === 'slow') await delay(3500)
      return undefined
    })
    const { server, db } = connected ? renderApp('default', '#/') : renderApp('default', '#/', state)
    db.jobs = []
    await screen.findAllByText('Weekly sync: release planning')
    if (connected) {
      await screen.findByRole('button', { name: 'New recording' })
      server.use(state)
    }
    // Without a new revision, so only the reading again can bring it.
    for (const meeting of db.meetings) if (meeting.id === 1) meeting.title = 'Renamed meanwhile'
    await screen.findAllByText('Renamed meanwhile', undefined, { timeout: 9000 })
  }, 20_000)

  it('asks again for what failed while the service was slow', async () => {
    let slow = true
    renderApp(
      'default',
      '#/',
      http.get(url('/events/state'), async () => {
        if (slow) await delay(3500)
      }),
      http.get(url('/meetings'), () => (slow ? HttpResponse.error() : undefined)),
    )
    await new Promise((resolve) => setTimeout(resolve, 3500))
    expect(screen.queryByText('Weekly sync: release planning')).not.toBeInTheDocument()
    slow = false
    await screen.findAllByText('Weekly sync: release planning', undefined, { timeout: 8000 })
  }, 20_000)

  it('keeps notes typed while saving fails when switching meetings', async () => {
    const { server, user } = renderApp('default', '#/meetings/1')
    server.use(http.put(url('/meetings/:id/note'), () => HttpResponse.json({ detail: 'disk full' }, { status: 500 })))
    await openNotes(user)
    await user.type(await screen.findByRole('textbox', { name: 'Your notes' }), 'Do not lose this')
    await screen.findByText('Not saved')
    await switchAwayAndBack(user)
    await waitFor(() => expect(notes().value).toContain('Do not lose this'))
  })

  it('keeps the newest text when a save is in flight during a meeting switch and a refetch', async () => {
    const { server, db, user } = renderApp('default', '#/meetings/1')
    let saving = false
    // Holds the save back, then falls through to the mock handler, which stores it.
    server.use(
      http.put(url('/meetings/:id/note'), async () => {
        saving = true
        await delay(600)
      }),
    )
    await openNotes(user)
    await user.type(await screen.findByRole('textbox', { name: 'Your notes' }), ' newest line')
    await waitFor(() => expect(saving).toBe(true))
    db.revision += 1
    await switchAwayAndBack(user)
    expect(notes().value).toContain('newest line')
    await new Promise((resolve) => setTimeout(resolve, 1200))
    expect(notes().value).toContain('newest line')
    expect(db.meetings.find((m) => m.id === 1)?.note).toContain('newest line')
  })
})

describe('meetings that change elsewhere', () => {
  it('leaves a meeting that was deleted elsewhere and says so', async () => {
    const { db } = renderApp('default', '#/meetings/5')
    await screen.findByRole('heading', { name: /Kaffeprat/ })
    db.meetings = db.meetings.filter((m) => m.id !== 5)
    db.revision += 1
    await screen.findByText(/no longer there/)
    expect(window.location.hash).toBe('#/')
  })

  it('drops a tag filter when that tag is deleted', async () => {
    const { db, user } = renderApp('default', '#/')
    // The list in the side menu: action items on the front page are named after their meeting too.
    const list = () => within(document.querySelector<HTMLElement>('[data-side-list]') ?? document.body)
    await waitFor(() => expect(list().getByText('Weekly sync: release planning')).toBeInTheDocument())
    await user.type(screen.getByRole('searchbox', { name: 'Search meetings' }), 'vend')
    await user.click(await screen.findByRole('button', { name: 'Filter by the tag Vendor' }))
    await waitFor(() => expect(list().queryByText('Weekly sync: release planning')).not.toBeInTheDocument())
    db.tags = db.tags.filter((t) => t.name !== 'Vendor')
    db.revision += 1
    await waitFor(() => expect(list().getByText('Weekly sync: release planning')).toBeInTheDocument())
  })
})

describe('closing the app', () => {
  it('does not hold the close for a delete that failed, but does send it', async () => {
    let tried = false
    const { user } = renderApp(
      'default',
      '#/meetings/5',
      http.delete(url('/meetings/:id'), () => {
        tried = true
        return HttpResponse.json({ detail: 'database is locked' }, { status: 500 })
      }),
    )
    await user.click(await screen.findByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
    await user.click(within(screen.getByRole('dialog', { name: 'Delete this meeting?' })).getByRole('button', { name: 'Delete' }))
    expect(await window.meetingNotes?.flushNotes()).toBe(true)
    expect(tried).toBe(true)
  })
})

describe('engines and failures', () => {
  it('names where a retry sends the text when the engine moved since the failed try', async () => {
    const { db, user } = renderApp('default', '#/meetings/3')
    for (const job of db.jobs) {
      if (job.meeting_id !== 3) continue
      job.engine = 'openai'
      job.destination = 'https://old.example.test:443'
    }
    const status = await screen.findByRole('region', { name: 'Status' })
    const retry = await within(status).findByRole('button', { name: 'Retry with llm.example.test' })
    await user.click(retry)
    await waitFor(() => expect(db.jobs.filter((j) => j.meeting_id === 3).at(-1)?.destination).toBe('https://llm.example.test:443'))
  })

  it('says plain Retry when the failed try went where the engine points now', async () => {
    const { db } = renderApp('default', '#/meetings/3')
    for (const job of db.jobs) {
      if (job.meeting_id !== 3) continue
      job.engine = 'openai'
      job.destination = 'https://llm.example.test:443'
    }
    const status = await screen.findByRole('region', { name: 'Status' })
    expect(await within(status).findByRole('button', { name: 'Retry' })).toBeInTheDocument()
    // Once the engines are known, the button still names no new address.
    await new Promise((resolve) => setTimeout(resolve, 300))
    expect(within(status).getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })

  it('offers another try with an engine choice after a failed redo', async () => {
    const { db, user } = renderApp('default', '#/meetings/8')
    const status = await screen.findByRole('region', { name: 'Status' })
    const engine = await within(status).findByRole('button', { name: 'Engine for the new try: Ollama on this PC' })
    await user.click(engine)
    await user.click(screen.getByRole('menuitemradio', { name: /^Claude \(API key\)/ }))
    await user.click(within(status).getByRole('button', { name: 'Try again' }))
    await waitFor(() => {
      const last = db.jobs.filter((j) => j.meeting_id === 8).at(-1)
      expect([last?.kind, last?.engine]).toEqual(['redo', 'claude_api'])
    })
  })

  it('says why a recording could not start', async () => {
    const { user } = renderApp(
      'default',
      '#/',
      http.post(url('/recording/start'), () => HttpResponse.json({ detail: 'no microphone was found' }, { status: 503 })),
    )
    await user.click(await screen.findByRole('button', { name: 'New recording' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/no microphone was found/i)
    // Small in the top bar, over the page, so there it can be put away.
    await user.click(screen.getByRole('button', { name: 'Hide the side menu' }))
    await user.click(await screen.findByRole('button', { name: 'Dismiss' }))
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
  })

  it('keeps a title that could not be saved, with the reason', async () => {
    const { user } = renderApp(
      'default',
      '#/meetings/1',
      http.patch(url('/meetings/:id'), () => HttpResponse.json({ detail: 'database is locked' }, { status: 500 })),
    )
    await user.click(await screen.findByRole('button', { name: 'Weekly sync: release planning' }))
    const field = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Title' })
    await user.clear(field)
    await user.type(field, 'A better title{Enter}')
    expect(await screen.findByText(/Title not saved: Database is locked/)).toBeInTheDocument()
    expect(field.value).toBe('A better title')
  })

  it('shows a failed tag change in the tag popover', async () => {
    const { user } = renderApp(
      'default',
      '#/meetings/1',
      http.put(url('/meetings/:id/tags/:tagId'), () => HttpResponse.json({ detail: 'database is locked' }, { status: 500 })),
    )
    await user.click(await screen.findByRole('button', { name: /^(Add tags|Tags:)/ }))
    const popover = screen.getByRole('dialog', { name: 'Tags for this meeting' })
    await user.click(within(popover).getByRole('checkbox', { name: 'Hiring' }))
    expect(await within(popover).findByText(/The tag was not changed: Database is locked/)).toBeInTheDocument()
  })

  it('says which line of the word list is too long, and saves the list once it is put right', async () => {
    const { db, user } = renderApp('default', '#/settings/words')
    const field = await screen.findByRole<HTMLTextAreaElement>('textbox', { name: 'Words, one per line' })
    const before = [...db.words]
    await user.clear(field)
    await user.paste(`Grafana\n${'Anna; '.repeat(20)}`)
    await user.tab()
    expect(await screen.findByRole('alert')).toHaveTextContent(/^Not saved: “Anna; Anna; .*…” is longer than 100 characters/)
    expect(field).toBeInvalid()
    expect(db.words).toEqual(before)
    await user.clear(field)
    await user.paste('Grafana\nAnna')
    await user.tab()
    await waitFor(() => expect(db.words).toEqual(['Grafana', 'Anna']))
    expect(screen.queryByText(/longer than/)).not.toBeInTheDocument()
  })
})

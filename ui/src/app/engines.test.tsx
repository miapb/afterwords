import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import type { QueryClient } from '@tanstack/react-query'
import { delay, http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { MOCK_CONNECTION } from '../api/connection'
import { engineStatuses, type MockDb, type Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { openTab } from './openTab'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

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
  db.engines.claudeApi.keySet = false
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
  return { db, client, user: userEvent.setup() }
}

const FAKE_KEY = 'fake-test-key-0000'

// Settings show one engine at a time: the one picked in the Engine list.
const card = async (name: string) => {
  const list = await screen.findByLabelText('Engine', { selector: 'select' })
  const option = within(list)
    .getAllByRole<HTMLOptionElement>('option')
    .find((o) => o.textContent.startsWith(name))
  if (!option) throw new Error(`no engine ${name}`)
  fireEvent.change(list, { target: { value: option.value } })
  return screen.findByRole('region', { name })
}

/** Everything the query client keeps: query data, keys, and mutation variables. */
function cached(client: QueryClient): string {
  return JSON.stringify([
    client.getQueryCache().getAll().map((q) => [q.queryKey, q.state.data]),
    client.getMutationCache().getAll().map((m) => m.state.variables),
  ])
}

describe('redo summary', () => {
  it('chooses the engine there, says where the text goes, refuses one that is not ready and keeps the choice', async () => {
    const { db, user } = renderApp('default', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (meeting) meeting.engine = 'claude_api'
    await screen.findByRole('heading', { level: 1, name: /^Weekly sync/ })
    expect(screen.queryByRole('button', { name: /^Summary engine/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Redo summary' }))
    const form = screen.getByRole('dialog', { name: 'Redo the summary' })
    const select = within(form).getByRole('combobox', { name: 'Engine' })
    expect(select).toHaveValue('claude_api')
    expect(within(form).getByText('No Claude API key is set.')).toBeInTheDocument()
    expect(within(form).getByRole('button', { name: 'Redo' })).toBeDisabled()
    expect(within(form).getByRole('button', { name: 'Set up in Settings' })).toBeInTheDocument()

    await user.selectOptions(select, 'openai')
    expect(within(form).getByText(/sent to llm\.example\.test/)).toBeInTheDocument()
    await user.click(within(form).getByRole('button', { name: 'Redo' }))
    expect(screen.queryByRole('dialog', { name: 'Redo the summary' })).not.toBeInTheDocument()
    await waitFor(() => expect(meeting?.engine).toBe('openai'))
    expect(db.jobs.filter((j) => j.meeting_id === 1).at(-1)).toMatchObject({ kind: 'redo', engine: 'openai' })
  })
})

describe('where the text goes', () => {
  /** The meeting's texts so far, as one summary that went there. */
  const wentTo = (db: MockDb, id: number, destination: string) => {
    const last = db.summaries.filter((s) => s.meeting_id === id).at(-1)
    if (!last) throw new Error('no summary')
    db.summaries = [...db.summaries.filter((s) => s.meeting_id !== id), { ...last, engine: 'openai', destination }]
    db.comparisons = db.comparisons.filter((c) => c.meeting_id !== id)
    db.questions = db.questions.filter((q) => q.meeting_id !== id)
  }

  it('says where the text of a meeting went, whatever engine is chosen now', async () => {
    const { db } = renderApp('localgeneral', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (meeting) meeting.engine = 'ollama'
    wentTo(db, 1, 'Ours (one.example.test)')
    const chip = await screen.findByText('Sent to one.example.test')
    expect(chip.parentElement).toHaveAttribute('title', 'Text of this meeting was sent to Ours (one.example.test). No sound was sent.')
  })

  it('names every service that had the text', async () => {
    const { db } = renderApp('default', '#/meetings/1')
    const first = db.summaries.find((s) => s.meeting_id === 1)
    if (first) db.summaries.push({ ...first, id: 9_999, engine: 'openai', destination: 'one.example.test' })
    const chip = await screen.findByText('Sent to 2 services')
    expect(chip.parentElement).toHaveAttribute('title', expect.stringContaining('Anthropic (api.anthropic.com) and one.example.test'))
  })

  it('does not say that a meeting kept on this PC was sent, after the address was changed', async () => {
    const { db, user } = renderApp('default', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (meeting) meeting.engine = 'openai'
    wentTo(db, 1, 'this PC (localhost)')
    expect(await screen.findByRole('heading', { name: 'Decisions' })).toBeInTheDocument()
    // Shown from the engine list, so the list has loaded.
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Redo summary' }))
    const form = screen.getByRole('dialog', { name: 'Redo the summary' })
    expect(await within(form).findByText(/are sent to llm\.example\.test/)).toBeInTheDocument()
    expect(screen.queryByText(/^Sent to|text goes to/)).not.toBeInTheDocument()
  })

  it('says where the text goes while a summary waits', async () => {
    const { db } = renderApp('default', '#/meetings/1')
    wentTo(db, 1, 'this PC (localhost)')
    const job = db.jobs.find((j) => j.state === 'queued')
    if (!job) throw new Error('no queued job')
    db.jobs.push({ ...job, id: 9_999, meeting_id: 1, kind: 'redo', step: 'summarize', engine: 'openai', destination: 'https://llm.example.test:443' })
    expect(await screen.findByText('The text goes to llm.example.test')).toBeInTheDocument()
    expect(screen.queryByText(/^Sent to/)).not.toBeInTheDocument()
  })

  it('says for notes without a recording where combining them sends the text', async () => {
    const { db } = renderApp('default', '#/meetings/11')
    const meeting = db.meetings.find((m) => m.id === 11)
    if (!meeting) throw new Error('no meeting')
    Object.assign(meeting, { recorded: false, engine: 'openai' })
    db.summaries = db.summaries.filter((s) => s.meeting_id !== 11)
    expect(await screen.findByText('When combined, the text goes to llm.example.test')).toBeInTheDocument()
  })

  it('keeps saying where such notes went when another engine is chosen for the next time', async () => {
    const { db } = renderApp('default', '#/meetings/11')
    const meeting = db.meetings.find((m) => m.id === 11)
    const example = db.summaries[0]
    if (!meeting || !example) throw new Error('no meeting')
    meeting.engine = 'openai'
    db.summaries.push({ ...example, id: 9_999, meeting_id: 11, engine: 'claude_api', destination: 'Anthropic (api.anthropic.com)' })
    const chip = await screen.findByText('Sent to api.anthropic.com')
    await waitFor(() =>
      expect(chip.parentElement).toHaveAttribute('title', expect.stringMatching(/are sent to llm\.example\.test when you combine them\. .*was sent to Anthropic/)),
    )
  })

  it('says nothing leaves the PC for the general engine pointed at this PC', async () => {
    const { db, user } = renderApp('localgeneral', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (meeting) meeting.engine = 'openai'
    wentTo(db, 1, 'this PC (localhost)')
    await screen.findByRole('heading', { level: 1, name: /^Weekly sync/ })
    expect(screen.queryByText(/^Sent to/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Redo summary' }))
    expect(within(screen.getByRole('dialog', { name: 'Redo the summary' })).getByText('Nothing leaves this PC.')).toBeInTheDocument()
  })

  it('says where the text goes for each engine in Settings', async () => {
    renderApp('default', '#/settings')
    expect(within(await card('llm.example.test')).getByText('Sent to llm.example.test')).toBeInTheDocument()
    expect(within(await card('Ollama on this PC')).getByText('Stays on this PC')).toBeInTheDocument()
    expect(within(await card('Ollama on this PC')).getByText('Ollama is not running at http://127.0.0.1:11434.')).toBeInTheDocument()
  })
})

describe('the key field', () => {
  it('is never prefilled, clears after saving and keeps the key out of the page and the caches', async () => {
    const sent: unknown[] = []
    const { db, client, user } = renderApp(
      'default',
      '#/settings',
      http.put(url('/engines/claude_api/key'), async ({ request }) => {
        sent.push(await request.clone().json())
      }),
    )
    const section = await card('Claude (API key)')
    const input = within(section).getByLabelText('API key')
    expect(input).toHaveAttribute('type', 'password')
    expect(input).toHaveAttribute('autocomplete', 'off')
    expect(input).toHaveValue('')
    await user.type(input, FAKE_KEY)
    await user.click(within(section).getByRole('button', { name: 'Save key' }))
    expect(await within(section).findByText('A key is saved.')).toBeInTheDocument()
    expect(within(section).queryByLabelText('API key')).not.toBeInTheDocument()
    expect(within(section).getByRole('button', { name: 'Replace' })).toHaveFocus()
    expect(await within(section).findByText('The key works.')).toBeInTheDocument()
    expect(db.engines.claudeApi.keySet).toBe(true)
    expect(sent).toEqual([{ key: FAKE_KEY }])
    expect(document.body.innerHTML).not.toContain(FAKE_KEY)
    expect(cached(client)).not.toContain(FAKE_KEY)
    expect(JSON.stringify(localStorage)).not.toContain(FAKE_KEY)
    expect(window.location.href).not.toContain(FAKE_KEY)

    await user.click(within(section).getByRole('button', { name: 'Replace' }))
    const again = within(section).getByLabelText('New API key')
    expect(again).toHaveValue('')
    expect(again).toHaveFocus()
  })

  it('says when the Claude key comes from the environment, and offers no Remove for it', async () => {
    const { db, user } = renderApp('default', '#/settings')
    db.engines.claudeApi = { ...db.engines.claudeApi, keySet: false, keyFromEnv: true }
    const section = await card('Claude (API key)')
    expect(within(section).getByText('Uses the key in ANTHROPIC_API_KEY.')).toBeInTheDocument()
    expect(within(section).getByText(/Use a key made for this app alone, with a monthly spend limit/)).toBeInTheDocument()
    expect(within(section).queryByRole('button', { name: 'Remove' })).not.toBeInTheDocument()
    await user.click(within(section).getByRole('button', { name: 'Save a key' }))
    expect(within(section).getByLabelText('New API key')).toHaveFocus()
  })

  it('does not call Claude the default until it is chosen, when the key comes from the environment', async () => {
    const { db, user } = renderApp('default', '#/settings')
    db.engines.setupDone = false
    db.engines.claudeApi = { ...db.engines.claudeApi, keySet: false, keyFromEnv: true }
    db.settings = { ...db.settings, default_engine: 'claude_api' }
    const section = await card('Claude (API key)')
    expect(within(section).getByText('Found a key in ANTHROPIC_API_KEY. New meetings use it once you choose this engine.')).toBeInTheDocument()
    expect(within(section).queryByText('Default')).not.toBeInTheDocument()
    await user.click(within(section).getByRole('button', { name: 'Use Claude (API key) as default' }))
    expect(await within(section).findByText('Default')).toBeInTheDocument()
    expect(await within(section).findByText('Uses the key in ANTHROPIC_API_KEY.')).toBeInTheDocument()
  })

  it('does not say that a recording is sent to Claude before it is chosen', async () => {
    const { db } = renderApp('default', '#/settings')
    db.engines.setupDone = false
    db.engines.claudeApi = { ...db.engines.claudeApi, keySet: false, keyFromEnv: true }
    // The engines are known from here on, so the meeting's first picture is its last.
    expect(await within(await card('Claude (API key)')).findByText(/^Found a key in ANTHROPIC_API_KEY/)).toBeInTheDocument()
    const waiting = db.jobs.find((j) => j.state === 'queued')
    if (!waiting) throw new Error('no queued job')
    waiting.destination = 'https://api.anthropic.com:443'
    act(() => {
      window.location.hash = `#/meetings/${waiting.meeting_id}`
    })
    expect(await screen.findByRole('button', { name: 'More actions' })).toBeInTheDocument()
    expect(screen.queryByText(/(Sent|goes) to api\.anthropic\.com/)).not.toBeInTheDocument()
  })

  it('removes the key only after the confirmation, and gives focus back on Cancel', async () => {
    const { db, user } = renderApp('default', '#/settings')
    const section = await card('llm.example.test')
    expect(within(section).getByText('A key is saved.')).toBeInTheDocument()
    const remove = within(section).getByRole('button', { name: 'Remove' })
    await user.click(remove)
    const confirm = screen.getByRole('dialog', { name: 'Remove the saved key?' })
    await user.click(within(confirm).getByRole('button', { name: 'Cancel' }))
    expect(remove).toHaveFocus()
    expect(db.engines.openai.keySet).toBe(true)

    await user.click(remove)
    await user.click(within(screen.getByRole('dialog', { name: 'Remove the saved key?' })).getByRole('button', { name: 'Remove' }))
    const input = await within(section).findByLabelText('API key')
    expect(input).toHaveFocus()
    expect(db.engines.openai.keySet).toBe(false)
    expect(within(section).getByText('No API key is set for llm.example.test.')).toBeInTheDocument()
  })

  it('shows why a key was refused, next to the field, without the key', async () => {
    const { user } = renderApp('default', '#/settings')
    const section = await card('Claude (API key)')
    const input = within(section).getByLabelText('API key')
    await user.type(input, 'short')
    await user.click(within(section).getByRole('button', { name: 'Save key' }))
    const error = await within(section).findByText('That does not look like an API key: 8 to 500 characters, no spaces.')
    expect(input).toHaveAttribute('aria-invalid', 'true')
    expect(input.getAttribute('aria-describedby')).toContain(error.id)
  })
})

describe('Test', () => {
  it('says it is testing, then that it works with the time', async () => {
    const { db, user } = renderApp('default', '#/settings')
    db.engines.testDelayMs = 300
    const section = await card('llm.example.test')
    const test = within(section).getByRole('button', { name: 'Test' })
    await user.click(test)
    expect(within(section).getByRole('button', { name: 'Testing…' })).toHaveAttribute('aria-disabled', 'true')
    expect(within(section).getByText('Testing. This can take up to 30 seconds.')).toBeInTheDocument()
    expect(await within(section).findByText('Works (1.2 s).')).toBeInTheDocument()
  })

  it('gives the reason when the test fails', async () => {
    const { db, user } = renderApp('default', '#/settings')
    db.engines.testDelayMs = 0
    db.engines.tests.openai = { ok: false, reason: 'The service refused the key (401).', elapsedMs: 420 }
    const section = await card('llm.example.test')
    await user.click(within(section).getByRole('button', { name: 'Test' }))
    const result = await within(section).findByText('Did not work: The service refused the key (401).')
    expect(result.closest('[aria-live]')).toHaveAttribute('aria-live', 'polite')
  })

  it.each([
    ['tests what was just saved, and the result stays', undefined, 'Works (1.2 s).'],
    ['does not test the old value when the save fails', { detail: 'disk full' }, 'Not tested: something above is not saved.'],
  ])('%s', async (_, failure, shown) => {
    const order: string[] = []
    const { user } = renderApp(
      'default',
      '#/settings',
      http.patch(url('/engines/openai'), async () => {
        await delay(300)
        order.push('saved')
        return failure && HttpResponse.json(failure, { status: 503 })
      }),
      http.post(url('/engines/openai/test'), () => {
        order.push('tested')
      }),
    )
    const section = await card('llm.example.test')
    const context = within(section).getByLabelText('Context size (tokens)')
    await user.clear(context)
    await user.type(context, '8192')
    await user.click(within(section).getByRole('button', { name: 'Test' }))
    expect(await within(section).findByText(shown)).toBeInTheDocument()
    expect(within(section).getByRole('button', { name: 'Test' })).toBeInTheDocument()
    expect(order).toEqual(failure ? ['saved'] : ['saved', 'tested'])
  })

  it.each([
    ['Context size (tokens)', '100', /At least 4096 tokens\./],
    ['Context size (tokens)', 'many', /Enter a whole number of tokens\./],
    ['Address', 'http://example.com/v1', /https/],
  ])('does not test the old value while %s shows one that was refused', async (label, refused, reason) => {
    const { user } = renderApp('default', '#/settings')
    const section = await card('llm.example.test')
    const field = within(section).getByLabelText<HTMLInputElement>(label)
    const before = field.value
    await user.clear(field)
    await user.type(field, refused)
    await user.tab()
    await waitFor(() => expect(field).toHaveAccessibleDescription(reason))
    await user.click(within(section).getByRole('button', { name: 'Test' }))
    expect(await within(section).findByText('Not tested: something above is not saved.')).toBeInTheDocument()

    await user.clear(field)
    await user.type(field, before.slice(0, -1))
    // While it is typed: when the field is left, the button must not move away from under the mouse.
    expect(field).toBeValid()
    await user.type(field, before.slice(-1))
    await user.click(within(section).getByRole('button', { name: 'Test' }))
    expect(await within(section).findByText('Works (1.2 s).')).toBeInTheDocument()
  })

  it('does not blame a new name for the model that the service before refused', async () => {
    const { user } = renderApp(
      'default',
      '#/settings',
      http.patch(url('/engines/openai'), async ({ request }) => {
        const { model } = (await request.clone().json()) as { model?: string }
        return model === 'refused' ? HttpResponse.json({ detail: 'disk full' }, { status: 503 }) : undefined
      }),
    )
    const section = await card('llm.example.test')
    await user.clear(within(section).getByLabelText('Model'))
    await user.type(within(section).getByLabelText('Model'), 'refused{Enter}')
    await waitFor(() => expect(within(section).getByLabelText('Model')).toBeInvalid())
    const address = within(section).getByLabelText('Address')
    await user.clear(address)
    await user.type(address, 'http://localhost:9090/v1{Enter}')
    await waitFor(() => expect(screen.getByLabelText('Model')).toBeValid())
    await user.type(screen.getByLabelText('Model'), 'x')
    expect(screen.getByLabelText('Model')).toBeValid()
  })

  it('sends a refused value again on Enter, not when its field is left', async () => {
    let sent = 0
    const { user } = renderApp(
      'default',
      '#/settings',
      http.patch(url('/engines/openai'), () => {
        sent++
        return HttpResponse.json({ detail: 'disk full' }, { status: 503 })
      }),
    )
    const section = await card('llm.example.test')
    for (const label of ['Context size (tokens)', 'Model']) {
      sent = 0
      const field = within(section).getByLabelText(label)
      await user.clear(field)
      await user.type(field, '8192{Enter}')
      await waitFor(() => expect(field).toBeInvalid())
      await user.click(within(section).getByRole('button', { name: 'Test' }))
      expect(await within(section).findByText('Not tested: something above is not saved.')).toBeInTheDocument()
      expect(sent).toBe(1)
      await user.type(field, '{Enter}')
      await waitFor(() => expect(sent).toBe(2))
      await waitFor(() => expect(field).toBeInvalid())
    }
  })

  it.each([
    ['comes after a key that is being saved, and after its check', undefined, 'Works (1.2 s).'],
    ['does not test the old key when the new one is not saved', { detail: 'store locked' }, 'Not tested: something above is not saved.'],
  ])('%s', async (_, failure, shown) => {
    const order: string[] = []
    const { user } = renderApp(
      'default',
      '#/settings',
      http.put(url('/engines/openai/key'), async () => {
        await delay(100)
        order.push('saved')
        return failure && HttpResponse.json(failure, { status: 503 })
      }),
      http.get(url('/engines/openai/models'), async () => {
        await delay(100)
        order.push('checked')
      }),
      http.post(url('/engines/openai/test'), () => {
        order.push('tested')
      }),
    )
    const section = await card('llm.example.test')
    await user.click(within(section).getByRole('button', { name: 'Replace' }))
    await user.type(within(section).getByLabelText('New API key'), 'invented-key{Enter}')
    await user.click(within(section).getByRole('button', { name: 'Test' }))
    expect(await within(section).findByText(shown)).toBeInTheDocument()
    // Long enough for a late check to take its place.
    await delay(200)
    expect(within(section).getByText(shown)).toBeInTheDocument()
    expect(order).toEqual(failure ? ['saved'] : ['saved', 'checked', 'tested'])
  })
})

describe('the general engine fields', () => {
  it('shows field errors from the service next to the field and saves a good value', async () => {
    const { db, user } = renderApp('default', '#/settings')
    const section = await card('llm.example.test')
    const address = within(section).getByLabelText('Address')
    await user.clear(address)
    await user.type(address, 'http://llm.example.test/v1')
    await user.tab()
    const error = await within(section).findByText(
      'The service address for llm.example.test must use https://; plain http is only allowed on this PC.',
    )
    expect(address).toHaveAttribute('aria-invalid', 'true')
    expect(address.getAttribute('aria-describedby')).toContain(error.id)
    expect(address).toHaveValue('http://llm.example.test/v1')
    expect(db.engines.openai.baseUrl).toBe('https://llm.example.test/v1')

    const context = within(section).getByLabelText('Context size (tokens)')
    await user.clear(context)
    await user.type(context, '100{Enter}')
    expect(await within(section).findByText('At least 4096 tokens.')).toBeInTheDocument()

    await user.clear(address)
    await user.type(address, 'https://llm2.example.test/v1')
    await user.tab()
    await waitFor(() => expect(db.engines.openai.baseUrl).toBe('https://llm2.example.test/v1'))
    expect(await screen.findByRole('region', { name: 'llm2.example.test' })).toBeInTheDocument()
    // The key belonged to the old address.
    expect(db.engines.openai.keySet).toBe(false)
  })

  it('fills in the address and name of a known service from its button', async () => {
    const { db, user } = renderApp('default', '#/settings')
    const section = await card('llm.example.test')
    await user.click(within(section).getByRole('button', { name: 'OpenRouter' }))
    await waitFor(() => expect(db.engines.openai.baseUrl).toBe('https://openrouter.ai/api/v1'))
    const renamed = await screen.findByRole('region', { name: 'OpenRouter' })
    expect(within(renamed).getByRole('button', { name: 'OpenRouter' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('makes a ready engine the default', async () => {
    const { db, user } = renderApp('default', '#/settings')
    const section = await card('llm.example.test')
    await user.click(within(section).getByRole('button', { name: 'Use llm.example.test as default' }))
    expect(await within(section).findByText('Default')).toBeInTheDocument()
    expect(db.settings.default_engine).toBe('openai')
    expect(within(await card('Claude (API key)')).getByRole('button', { name: 'Use Claude (API key) as default' })).toBeDisabled()
  })
})

describe('a value corrected while the one before it is being saved', () => {
  const FIELDS = [
    ['Address', 'base_url', 'https://one.example.test/v1', 'https://two.example.test/v1'],
    ['Display name', 'display_name', 'One', 'Two'],
    ['Model', 'model', 'model-one', 'model-two'],
    ['Context size (tokens)', 'context_tokens', '8192', '16384'],
  ] as const
  type Answer = 'saved' | 'refused'

  /** Types the first value and presses Enter. The answers wait for `arrive`. */
  async function typeFirst([label, name, first]: readonly [string, string, string, string], answer: Answer = 'saved') {
    let arrive: () => void = () => undefined
    const held = new Promise<void>((resolve) => {
      arrive = resolve
    })
    const sent: string[] = []
    const app = renderApp(
      'default',
      '#/settings',
      http.patch(url('/engines/openai'), async ({ request }) => {
        sent.push(String(((await request.clone().json()) as Record<string, unknown>)[name]))
        const isFirst = sent.length === 1
        await held
        return isFirst && answer === 'refused' ? HttpResponse.json({ detail: 'disk full' }, { status: 503 }) : undefined
      }),
    )
    await card('llm.example.test')
    // Looked up each time: the page may put another field in its place.
    const field = () => screen.getByLabelText<HTMLInputElement>(label)
    const type = (text: string) => app.user.type(field(), `{Control>}a{/Control}${text}`)
    await type(`${first}{Enter}`)
    await waitFor(() => expect(sent).toEqual([first]))
    return { ...app, arrive, field, sent, type }
  }

  it.each(FIELDS)('is saved after it, and stays: %s', async (...of) => {
    const [, , first, second] = of
    const { user, arrive, field, sent, type } = await typeFirst(of)
    await type(second)
    await user.tab()
    // One at a time, so that the first can't come last.
    expect(sent).toEqual([first])
    expect(field()).toHaveValue(second)
    arrive()
    await waitFor(() => expect(sent).toEqual([first, second]))
    await screen.findByText('Saved.')
    // Long enough for the answers to be shown.
    await delay(100)
    expect(field()).toHaveValue(second)
    expect(sent).toEqual([first, second])
  })

  it.each(FIELDS)('stays while it is being typed: %s', async (...of) => {
    const [, , first, second] = of
    const { user, arrive, field, sent, type } = await typeFirst(of)
    await type(second.slice(0, -1))
    arrive()
    await screen.findByText('Saved.')
    await delay(100)
    expect(field()).toHaveValue(second.slice(0, -1))
    expect(field()).toHaveFocus()
    await user.keyboard(second.slice(-1))
    await user.tab()
    await waitFor(() => expect(sent).toEqual([first, second]))
  })

  it.each(FIELDS)('does not get the error of the one before, and is saved: %s', async (...of) => {
    const [, , first, second] = of
    const { user, arrive, field, sent, type } = await typeFirst(of, 'refused')
    await type(second)
    arrive()
    await screen.findByText('Not saved: Disk full.')
    expect(field()).toBeValid()
    expect(field()).toHaveValue(second)
    await user.tab()
    await waitFor(() => expect(sent).toEqual([first, second]))
    await screen.findByText('Saved.')
    expect(field()).toBeValid()
  })

  it('is not sent twice by Enter and by leaving the field, also when it is refused', async () => {
    const { user, arrive, field, sent } = await typeFirst(FIELDS[1], 'refused')
    await user.tab()
    arrive()
    await waitFor(() => expect(field()).toBeInvalid())
    expect(field()).toHaveAccessibleDescription(/Disk full\./)
    await delay(50)
    expect(sent).toEqual(['One'])
  })

  it('is saved when it is what was there before', async () => {
    const { db, user, arrive, field, sent, type } = await typeFirst(FIELDS[3])
    const before = String(db.engines.openai.contextTokens)
    await type(before)
    await user.tab()
    arrive()
    await waitFor(() => expect(sent).toEqual(['8192', before]))
    await waitFor(() => expect(String(db.engines.openai.contextTokens)).toBe(before))
    expect(field()).toHaveValue(before)
  })

  it.each(['saved', 'refused'] as const)('is what Test waits for, when the one before was %s', async (answer) => {
    const { db, user, arrive, type } = await typeFirst(FIELDS[3], answer)
    db.engines.testDelayMs = 0
    await type('16384')
    await user.click(screen.getByRole('button', { name: 'Test' }))
    arrive()
    await screen.findByText('Works (1.2 s).')
    expect(db.engines.openai.contextTokens).toBe(16384)
  })

  it('is saved also when the page is left', async () => {
    const { arrive, sent, type } = await typeFirst(FIELDS[1])
    await type('Two{Enter}')
    act(() => {
      window.location.hash = '#/'
    })
    await waitFor(() => expect(screen.queryByLabelText('Display name')).not.toBeInTheDocument())
    arrive()
    await waitFor(() => expect(sent).toEqual(['One', 'Two']))
  })

  it('does not take the place of a service that is chosen after it', async () => {
    const { db, user, arrive, sent, type } = await typeFirst(FIELDS[0])
    await type(FIELDS[0][3])
    await user.click(screen.getByRole('button', { name: 'Groq' }))
    arrive()
    await waitFor(() => expect(db.engines.openai.baseUrl).toBe('https://api.groq.com/openai/v1'))
    await delay(100)
    expect(db.engines.openai.baseUrl).toBe('https://api.groq.com/openai/v1')
    expect(sent).not.toContain(FIELDS[0][3])
  })

  it('is not saved after a click on the service that is saved', async () => {
    const { user, arrive, sent } = await startWithGroq()
    await user.type(screen.getByLabelText('Address'), '{Control>}a{/Control}http://localhost:8080/v1{Enter}')
    await user.type(screen.getByLabelText('Address'), '{Control>}a{/Control}http://localhost:9090/v1')
    await user.click(screen.getByRole('button', { name: 'Groq' }))
    arrive()
    await screen.findByText('Saved.')
    await delay(100)
    expect(sent).toEqual(['http://localhost:8080/v1'])
  })

  it.each([
    ['address', 'http://localhost:8080/v1'],
    ['model', 'model-one'],
  ])('does not come after a service that is chosen while a first %s is saved', async (name, first) => {
    const { db, user, arrive, order } = await startWithGroqLate()
    const label = name === 'address' ? 'Address' : 'Model'
    await user.type(screen.getByLabelText(label), `{Control>}a{/Control}${first}{Enter}`)
    await waitFor(() => expect(order).toEqual([`${first} sent`]))
    await user.click(screen.getByRole('button', { name: 'Mistral' }))
    // Shown at once, though it waits.
    expect(screen.getByRole('button', { name: 'Mistral' })).toHaveAttribute('aria-pressed', 'true')
    await delay(50)
    arrive()
    await waitFor(() => expect(db.engines.openai.baseUrl).toBe('https://api.mistral.ai/v1'))
    expect(order).toEqual([`${first} sent`, `${first} answered`, 'https://api.mistral.ai/v1 sent', 'https://api.mistral.ai/v1 answered'])
    expect(await screen.findByLabelText('Address')).toHaveValue('https://api.mistral.ai/v1')
    expect(screen.getByLabelText('Model')).toHaveValue('')
  })

  it.each(['saved', 'refused'] as const)('goes back to the service from before when that is chosen, and the address was %s', async (answer) => {
    const { db, user, arrive, order } = await startWithGroqLate(answer)
    db.engines.openai.model = 'kept'
    await user.type(screen.getByLabelText('Address'), '{Control>}a{/Control}http://localhost:8080/v1')
    await user.click(screen.getByRole('button', { name: 'Groq' }))
    await waitFor(() => expect(order).toHaveLength(1))
    arrive()
    await waitFor(() => expect(order).toHaveLength(2))
    await waitFor(() => expect(screen.queryByText('Choosing Groq…')).not.toBeInTheDocument())
    expect(db.engines.openai).toMatchObject({ baseUrl: 'https://api.groq.com/openai/v1', model: answer === 'refused' ? 'kept' : '' })
    expect(screen.getByLabelText('Address')).toHaveValue('https://api.groq.com/openai/v1')
    expect(screen.getByRole('button', { name: 'Groq' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('is not tested before the service that is chosen after it is saved', async () => {
    const order: string[] = []
    const { user, arrive } = await startWithGroqLate('saved', [
      http.post(url('/engines/openai/test'), () => {
        order.push('tested')
      }),
      http.patch(url('/engines/openai'), async ({ request }) => {
        const { base_url } = (await request.clone().json()) as { base_url?: string }
        if (!base_url?.includes('mistral')) return
        await delay(100)
        order.push('Mistral saved')
      }),
    ])
    await user.type(screen.getByLabelText('Model'), 'model-one{Enter}')
    await user.click(screen.getByRole('button', { name: 'Test' }))
    await user.click(screen.getByRole('button', { name: 'Mistral' }))
    arrive()
    await waitFor(() => expect(order).toEqual(['Mistral saved', 'tested']))
  })

  it('keeps the name of an own service when a service that was chosen meanwhile is not saved after all', async () => {
    const { db, user, arrive } = await startWithGroqLate()
    db.engines.openai = { ...db.engines.openai, baseUrl: 'http://localhost:9090/v1', name: 'My server' }
    await user.click(screen.getByRole('button', { name: 'Another service' }))
    // The page reads the own service.
    await user.click(screen.getByRole('button', { name: 'Test' }))
    await waitFor(() => expect(screen.getByLabelText('Address')).toHaveValue('http://localhost:9090/v1'))
    await user.type(screen.getByLabelText('Model'), 'model-one{Enter}')
    await user.click(screen.getByRole('button', { name: 'Mistral' }))
    await user.click(screen.getByRole('button', { name: 'Another service' }))
    await user.type(screen.getByLabelText('Address'), '{Control>}a{/Control}http://localhost:8080/v1{Enter}')
    arrive()
    await waitFor(() => expect(db.engines.openai.baseUrl).toBe('http://localhost:8080/v1'))
    expect(db.engines.openai.name).toBe('My server')
  })

  it('leaves no refused display name behind when the saved service is chosen', async () => {
    const { user, arrive } = await startWithGroqLate('saved', [
      http.patch(url('/engines/openai'), async ({ request }) => {
        const { base_url, display_name } = (await request.clone().json()) as { base_url?: string; display_name?: string }
        return base_url === undefined && display_name ? HttpResponse.json({ detail: 'disk full' }, { status: 503 }) : undefined
      }),
    ])
    arrive()
    await user.click(screen.getByRole('button', { name: 'Another service' }))
    await user.type(screen.getByLabelText('Display name'), '{Control>}a{/Control}Mine{Enter}')
    await waitFor(() => expect(screen.getByLabelText('Display name')).toBeInvalid())
    await user.click(screen.getByRole('button', { name: 'Groq' }))
    expect(screen.getByLabelText('Display name')).toBeValid()
    expect(screen.getByLabelText('Display name').closest('details')).not.toBeNull()
  })

  it('leaves a display name alone that is being typed when the address is saved', async () => {
    const { db, user, arrive, order } = await startWithGroqLate()
    await user.type(screen.getByLabelText('Address'), '{Control>}a{/Control}http://localhost:8080/v1{Enter}')
    await user.type(screen.getByLabelText('Display name'), '{Control>}a{/Control}My ser')
    arrive()
    await waitFor(() => expect(order).toHaveLength(2))
    await delay(100)
    expect(screen.getByLabelText('Display name')).toHaveValue('My ser')
    expect(screen.getByLabelText('Display name')).toHaveFocus()
    await user.keyboard('ver{Enter}')
    await waitFor(() => expect(db.engines.openai.name).toBe('My server'))
    await delay(100)
    expect(screen.getByLabelText('Display name')).toHaveValue('My server')
  })

  /** With Groq saved; the first change after it waits for `arrive`, and `order` says what came when. */
  async function startWithGroqLate(answer: 'saved' | 'refused' = 'saved', overrides: Handlers = []) {
    let arrive: () => void = () => undefined
    const held = new Promise<void>((resolve) => {
      arrive = resolve
    })
    const order: string[] = []
    const app = renderApp(
      'firstrun',
      '#/',
      ...overrides,
      http.patch(url('/engines/openai'), async ({ request }) => {
        const { base_url, model } = (await request.clone().json()) as { base_url?: string; model?: string }
        const what = base_url ?? model
        if (!what || what.includes('groq')) return
        order.push(`${what} sent`)
        const isFirst = order.length === 1
        if (isFirst) await held
        order.push(`${what} answered`)
        return isFirst && answer === 'refused' ? HttpResponse.json({ detail: 'disk full' }, { status: 503 }) : undefined
      }),
    )
    await app.user.click(await screen.findByRole('radio', { name: 'OpenAI or another service' }))
    await app.user.click(screen.getByRole('button', { name: 'Groq' }))
    await screen.findByLabelText('API key')
    return { ...app, arrive, order }
  }

  it('is saved in another field also after a click on the service that is saved', async () => {
    let arrive: () => void = () => undefined
    const held = new Promise<void>((resolve) => {
      arrive = resolve
    })
    const sent: (string | undefined)[] = []
    const { user } = await startWithGroq(
      http.patch(url('/engines/openai'), async ({ request }) => {
        const { base_url, model } = (await request.clone().json()) as { base_url?: string; model?: string }
        if (base_url) return
        sent.push(model)
        await held
      }),
    )
    await user.type(screen.getByLabelText('Model'), 'model-one{Enter}{Control>}a{/Control}model-two')
    await user.click(screen.getByRole('button', { name: 'Groq' }))
    arrive()
    await waitFor(() => expect(sent).toEqual(['model-one', 'model-two']))
    await delay(100)
    expect(screen.getByLabelText('Model')).toHaveValue('model-two')
  })

  it('goes away with its error on a click on the service that is saved', async () => {
    const { user, arrive } = await startWithGroq()
    arrive()
    await user.click(screen.getByRole('button', { name: 'Another service' }))
    await user.type(screen.getByLabelText('Address'), '{Control>}a{/Control}http://example.com/v1{Enter}')
    await waitFor(() => expect(screen.getByLabelText('Address')).toBeInvalid())
    await user.click(screen.getByRole('button', { name: 'Groq' }))
    expect(screen.getByLabelText('Address')).toHaveValue('https://api.groq.com/openai/v1')
    expect(screen.getByLabelText('Address')).toBeValid()
    await user.type(screen.getByLabelText('API key'), 'invented-key{Enter}')
    expect(await screen.findByText('A key is saved.')).toBeVisible()
  })

  it('stays when it is typed back to the first one, over another that waits', async () => {
    const { user, arrive, field, sent, type } = await typeFirst(FIELDS[1])
    await type('Two{Enter}')
    await type('One')
    arrive()
    await screen.findByText('Saved.')
    await user.tab()
    await delay(100)
    expect(field()).toHaveValue('One')
    expect(sent).toEqual(['One'])
  })

  /** With Groq saved; the answer to the next change waits for `arrive`. */
  async function startWithGroq(...overrides: Handlers) {
    let arrive: () => void = () => undefined
    const held = new Promise<void>((resolve) => {
      arrive = resolve
    })
    const sent: string[] = []
    const app = renderApp(
      'firstrun',
      '#/',
      ...overrides,
      http.patch(url('/engines/openai'), async ({ request }) => {
        const { base_url } = (await request.clone().json()) as { base_url?: string }
        if (!base_url || base_url.includes('groq')) return
        sent.push(base_url)
        await held
      }),
    )
    await app.user.click(await screen.findByRole('radio', { name: 'OpenAI or another service' }))
    await app.user.click(screen.getByRole('button', { name: 'Groq' }))
    await screen.findByLabelText('API key')
    return { ...app, arrive, sent }
  }

  it.each([
    ['of a known service', 'Groq', 'http://localhost:8080/v1', 'http://localhost:9090/v'],
    ['that turns out to be a known one', 'Another service', 'https://api.groq.com/openai/v1', 'https://api.groq.com/openai/v'],
  ])('stays while it is being typed, in the address %s', async (_, button, first, typed) => {
    let arrive: () => void = () => undefined
    const held = new Promise<void>((resolve) => {
      arrive = resolve
    })
    const { db, user } = renderApp(
      'firstrun',
      '#/',
      http.patch(url('/engines/openai'), async ({ request }) => {
        const { base_url } = (await request.clone().json()) as { base_url: string }
        if (base_url === first) await held
      }),
    )
    await user.click(await screen.findByRole('radio', { name: 'OpenAI or another service' }))
    await user.click(screen.getByRole('button', { name: button }))
    await user.type(await screen.findByLabelText('Address'), `{Control>}a{/Control}${first}{Enter}`)
    await user.keyboard(`{Control>}a{/Control}${typed}`)
    arrive()
    await waitFor(() => expect(db.engines.openai.baseUrl).toBe(first))
    await delay(100)
    expect(screen.getByLabelText('Address')).toHaveValue(typed)
    expect(screen.getByLabelText('Address')).toHaveFocus()
    await user.keyboard('2{Enter}')
    await waitFor(() => expect(db.engines.openai.baseUrl).toBe(`${typed}2`))
    await waitFor(() => expect(screen.getByLabelText('Address')).toHaveValue(`${typed}2`))
  })
})

describe('the steps and the models of a service', () => {
  const OPENAI = 'OpenAI or another service'
  const modelField = () => screen.getByRole('combobox', { name: 'Model' })

  it('gives the steps for a Claude key with a link to each page, folded away once a key is saved', async () => {
    const { user } = renderApp('firstrun', '#/')
    await user.click(await screen.findByRole('radio', { name: 'Claude (API key)' }))
    const guide = screen.getByText('How to get a key, step by step').closest('details')
    expect(guide).toHaveAttribute('open')
    const link = screen.getByRole('link', { name: /^Open API keys/ })
    expect(link).toHaveAttribute('href', 'https://platform.claude.com/keys/api-keys')
    expect(screen.getByRole('link', { name: /^Open Billing on claude\.ai/ })).toHaveAttribute(
      'href',
      'https://claude.ai/settings/billing',
    )
    expect(screen.getByText('Linked account').nextElementSibling).toHaveTextContent(/^Your own name, marked \(you\)/)
    expect(screen.getByText('Scope').nextElementSibling).toHaveTextContent(/^A workspace/)
    await user.type(screen.getByLabelText('API key'), FAKE_KEY)
    await user.click(screen.getByRole('button', { name: 'Save key' }))
    expect(await screen.findByText('The key works.')).toBeInTheDocument()
    expect(screen.getByText('How to get a key, step by step').closest('details')).not.toHaveAttribute('open')
  })

  it('sets up OpenAI from the service button to a chosen model, with nothing to type but the key', async () => {
    const { db, user } = renderApp('firstrun', '#/')
    await user.click(await screen.findByRole('radio', { name: OPENAI }))
    expect(screen.getByText('Choose a service to see the steps.')).toBeInTheDocument()
    expect(screen.queryByLabelText('API key')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'OpenAI' }))
    await user.type(await screen.findByLabelText('API key'), FAKE_KEY)
    await user.click(screen.getByRole('button', { name: 'Save key' }))
    expect(await screen.findByText('The key works. gpt-6.2-sol is chosen as the model.')).toBeInTheDocument()
    expect(db.engines.openai).toMatchObject({
      baseUrl: 'https://api.openai.com/v1',
      name: 'OpenAI',
      model: 'gpt-6.2-sol',
      contextTokens: 200_000,
    })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Finish' })).not.toHaveAttribute('aria-disabled'))
  })

  it('says why a saved key does not work', async () => {
    const { db, user } = renderApp('firstrun', '#/')
    db.engines.noModels.claude_api = 'Claude: the key was refused (HTTP 401). Check the API key in settings.'
    await user.click(await screen.findByRole('radio', { name: 'Claude (API key)' }))
    await user.type(screen.getByLabelText('API key'), FAKE_KEY)
    await user.click(screen.getByRole('button', { name: 'Save key' }))
    expect(await screen.findByText(/^Key saved, but the check failed: Claude: the key was refused/)).toBeInTheDocument()
    expect(screen.getAllByText(/the key was refused/)).toHaveLength(1)

    // It is not ready, and stays so until a check works.
    expect(await screen.findByText(/^The key was refused\. Check it and save a new one/)).toBeInTheDocument()
    expect(screen.queryByText(/^Ready\./)).toBeNull()
    expect(screen.queryByText(/listed no models/)).toBeNull()
    const finish = screen.getByRole('button', { name: 'Finish' })
    expect(finish).toHaveAttribute('aria-disabled', 'true')
    db.engines.tests.claude_api = { ok: true, reason: null, elapsedMs: 900 }
    await user.click(screen.getByRole('button', { name: 'Test' }))
    await waitFor(() => expect(finish).not.toHaveAttribute('aria-disabled'))
    expect(screen.getByText(/^Ready\./)).toBeInTheDocument()
  })

  it('waits with Finish until a new key is checked', async () => {
    let answer: (() => void) | undefined
    const held = new Promise<void>((resolve) => {
      answer = resolve
    })
    // Falls through to the mock service once let go.
    const { user } = renderApp('firstrun', '#/', http.get(url('/engines/claude_api/models'), async () => {
      await held
    }))
    await user.click(await screen.findByRole('radio', { name: 'Claude (API key)' }))
    await user.type(screen.getByLabelText('API key'), FAKE_KEY)
    await user.click(screen.getByRole('button', { name: 'Save key' }))
    expect(await screen.findByText('Finish is possible once the key is checked.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Finish' })).toHaveAttribute('aria-disabled', 'true')
    answer?.()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Finish' })).not.toHaveAttribute('aria-disabled'))
  })

  it('says that a key is refused also when the list of models finds it out', async () => {
    const { db, user } = renderApp('default', '#/settings')
    db.engines.claudeApi.keySet = true
    const section = await card('Claude (API key)')
    expect(within(section).getByText(/^Ready\./)).toBeInTheDocument()
    db.engines.noModels.claude_api = 'Claude: the key was refused (HTTP 401). Check the API key in settings.'
    await user.click(within(section).getByRole('combobox', { name: 'Model' }))
    expect(await within(section).findByText(/^The key was refused\. Check it/)).toBeInTheDocument()
  })

  it('shows the service clicked at once, while the answer is still on its way', async () => {
    let answer: (() => void) | undefined
    const held = new Promise<void>((resolve) => {
      answer = resolve
    })
    const sent: unknown[] = []
    const { db, user } = renderApp(
      'firstrun',
      '#/',
      http.patch(url('/engines/openai'), async ({ request }) => {
        sent.push(((await request.clone().json()) as { base_url: string }).base_url)
        // Falls through to the mock service once let go.
        await held
      }),
    )
    await user.click(await screen.findByRole('radio', { name: OPENAI }))
    await user.click(screen.getByRole('button', { name: /^LM Studio/ }))
    expect(screen.getByRole('button', { name: /^LM Studio/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('Looking for LM Studio on this PC…')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^Open LM Studio/ })).toBeInTheDocument()

    // A change of mind waits for the first answer, and is what stays.
    await user.click(screen.getByRole('button', { name: 'Mistral' }))
    expect(screen.getByRole('button', { name: 'Mistral' })).toHaveAttribute('aria-pressed', 'true')
    expect(sent).toEqual(['http://localhost:1234/v1'])
    answer?.()
    expect(await screen.findByLabelText('API key')).toBeInTheDocument()
    expect(sent).toEqual(['http://localhost:1234/v1', 'https://api.mistral.ai/v1'])
    expect(db.engines.openai.baseUrl).toBe('https://api.mistral.ai/v1')
    expect(screen.getByRole('button', { name: 'Mistral' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByText(/^(Looking for|Choosing) /)).not.toBeInTheDocument()
  })

  describe('when the address of another service is still being saved', () => {
    /** Types the address in the first run and goes on to the model; `arrive` lets the answer come. */
    async function goOnToTheModel() {
      let arrive: () => void = () => undefined
      const held = new Promise<void>((resolve) => {
        arrive = resolve
      })
      const app = renderApp(
        'firstrun',
        '#/',
        http.patch(url('/engines/openai'), async () => {
          await held
        }),
      )
      await app.user.click(await screen.findByRole('radio', { name: OPENAI }))
      await app.user.click(screen.getByRole('button', { name: 'Another service' }))
      await app.user.type(screen.getByLabelText('Address'), 'http://localhost:8080/v1{Enter}')
      await app.user.click(modelField())
      return { ...app, arrive }
    }
    const arrived = () => waitFor(() => expect(modelField()).toHaveAttribute('placeholder', 'Choose a model'))

    it('keeps the list of models open', async () => {
      const { arrive } = await goOnToTheModel()
      arrive()
      await arrived()
      expect(await screen.findByRole('listbox', { name: 'Models' })).toBeVisible()
      expect(modelField()).toHaveFocus()
    })

    it('keeps the name of a model that is being typed', async () => {
      const { db, user, arrive } = await goOnToTheModel()
      await user.keyboard('my-mo')
      arrive()
      await arrived()
      await user.keyboard('del{Enter}')
      await waitFor(() => expect(db.engines.openai.model).toBe('my-model'))
    })
  })

  it('stays with another service when the answer for the one clicked before comes late', async () => {
    let arrive: () => void = () => undefined
    const held = new Promise<void>((resolve) => {
      arrive = resolve
    })
    const { db, user } = renderApp(
      'firstrun',
      '#/',
      http.patch(url('/engines/openai'), async () => {
        await held
      }),
    )
    await user.click(await screen.findByRole('radio', { name: OPENAI }))
    await user.click(screen.getByRole('button', { name: /^LM Studio/ }))
    await user.click(screen.getByRole('button', { name: 'Another service' }))
    await user.type(screen.getByLabelText('Address'), 'http://loc')
    arrive()
    await waitFor(() => expect(db.engines.openai.name).toBe('LM Studio'))
    await screen.findByText('Saved.')
    await user.keyboard('alhost:8080/v1{Enter}')
    await waitFor(() => expect(db.engines.openai.baseUrl).toBe('http://localhost:8080/v1'))
  })

  it('gives another service nothing of the one that is still being saved', async () => {
    const sent: unknown[] = []
    const { user } = renderApp(
      'firstrun',
      '#/',
      http.patch(url('/engines/openai'), async ({ request }) => {
        sent.push(await request.clone().json())
        if (sent.length === 1) await delay('infinite')
      }),
    )
    await user.click(await screen.findByRole('radio', { name: OPENAI }))
    await user.click(screen.getByRole('button', { name: /^LM Studio/ }))
    await user.click(screen.getByRole('button', { name: 'Another service' }))
    await user.type(screen.getByLabelText('Address'), 'http://localhost:8080/v1{Enter}')
    await waitFor(() => expect(sent).toHaveLength(2))
    expect(sent[1]).toEqual({ base_url: 'http://localhost:8080/v1', display_name: '', model: '' })
  })

  it('leaves no error behind when the field it was about goes away', async () => {
    const { user } = renderApp('firstrun', '#/')
    await user.click(await screen.findByRole('radio', { name: OPENAI }))
    await user.click(screen.getByRole('button', { name: 'Groq' }))
    const address = await screen.findByLabelText('Address')
    await waitFor(() => expect(address).toHaveValue('https://api.groq.com/openai/v1'))
    await user.type(address, '{Control>}a{/Control}http://example.com/v1{Enter}')
    await waitFor(() => expect(address).toBeInvalid())
    await user.click(screen.getByRole('button', { name: 'Another service' }))
    const again = screen.getByLabelText('Address')
    expect(again).toHaveValue('https://api.groq.com/openai/v1')
    expect(again).toBeValid()
    await user.click(screen.getByRole('button', { name: 'Test' }))
    expect(await screen.findByText(/^(Works|Did not work)/)).toBeInTheDocument()
  })

  describe('with a key', () => {
    const [FIRST, OWN] = ['http://localhost:9090/v1', 'http://localhost:8080/v1']
    const KEY = 'invented-key'

    it('saves it once the address on the screen is saved, and only for that one', async () => {
      const { user, arrive, sent } = await startWithOwn()
      await user.type(screen.getByLabelText('Address'), `{Control>}a{/Control}${OWN}`)
      await user.type(screen.getByLabelText('API key'), `${KEY}{Enter}`)
      // Long enough for the key to be sent, if it did not wait.
      await delay(100)
      expect(sent).toEqual([OWN])
      arrive()
      expect(await screen.findByText('A key is saved.')).toBeVisible()
      expect(sent).toEqual([OWN, { key: KEY, base_url: OWN }])
    })

    it('saves it when the address was changed and set back', async () => {
      const { user, sent } = await startWithOwn()
      await user.type(screen.getByLabelText('Address'), `{Control>}a{/Control}${OWN}{Control>}a{/Control}${FIRST}`)
      await user.type(screen.getByLabelText('API key'), `${KEY}{Enter}`)
      expect(await screen.findByText('A key is saved.')).toBeVisible()
      expect(sent).toEqual([{ key: KEY, base_url: FIRST }])
    })

    it('shows the service that is chosen while it is being saved', async () => {
      let answered = false
      const { db, user } = await startWithOwn(
        http.put(url('/engines/openai/key'), async () => {
          const own = engineStatuses(db.settings, db.engines).find((e) => e.name === 'openai')
          await delay(300)
          answered = true
          return HttpResponse.json({ ...own, key_set: true })
        }),
      )
      await user.type(screen.getByLabelText('API key'), `${KEY}{Enter}`)
      await user.click(screen.getByRole('button', { name: 'Groq' }))
      await waitFor(() => expect(screen.getByLabelText('Address')).toHaveValue('https://api.groq.com/openai/v1'))
      expect(answered).toBe(false)
      await waitFor(() => expect(answered).toBe(true))
      await delay(50)
      expect(screen.getByRole('button', { name: 'Groq' })).toHaveAttribute('aria-pressed', 'true')
      expect(screen.queryByText('A key is saved.')).not.toBeInTheDocument()
    })

    it.each([
      [
        'the address was refused',
        async (user: UserEvent) =>
          user.type(screen.getByLabelText('Address'), '{Control>}a{/Control}http://example.com/v1'),
      ],
      [
        'another service came in between',
        async (user: UserEvent) => {
          await user.click(screen.getByRole('button', { name: /^LM Studio/ }))
          await user.click(screen.getByRole('button', { name: 'Another service' }))
        },
      ],
    ])('keeps it in its field when %s', async (_, change) => {
      const { db, user, arrive } = await startWithOwn()
      await change(user)
      await user.type(screen.getByLabelText('API key'), `${KEY}{Enter}`)
      arrive()
      expect(await screen.findByText(/^The service's address has changed or is not saved\./)).toBeVisible()
      expect(screen.getByLabelText('API key')).toHaveValue(KEY)
      expect(db.engines.openai.keySet).toBe(false)
      // Nothing is left behind: with an address that is saved it goes.
      await user.type(screen.getByLabelText('Address'), `{Control>}a{/Control}${OWN}`)
      await user.click(screen.getByRole('button', { name: 'Save key' }))
      expect(await screen.findByText('A key is saved.')).toBeVisible()
      expect(db.engines.openai).toMatchObject({ baseUrl: OWN, keySet: true })
    })

    it('asks again when it is saved for another address than the one known here', async () => {
      const { db, user } = await startWithOwn(
        http.put(url('/engines/openai/key'), () => {
          db.engines.openai = { ...db.engines.openai, baseUrl: `${FIRST}/other`, keySet: true }
          return HttpResponse.json(engineStatuses(db.settings, db.engines).find((e) => e.name === 'openai'))
        }),
      )
      await user.type(screen.getByLabelText('API key'), `${KEY}{Enter}`)
      expect(await screen.findByText('A key is saved.')).toBeVisible()
      expect(screen.getByLabelText('Address')).toHaveValue(`${FIRST}/other`)
    })

    /** With an own service stored; the answer to the next change waits for `arrive`. */
    async function startWithOwn(...overrides: Handlers) {
      let arrive: () => void = () => undefined
      const held = new Promise<void>((resolve) => {
        arrive = resolve
      })
      const sent: unknown[] = []
      const { db, user } = renderApp(
        'firstrun',
        '#/',
        ...overrides,
        http.patch(url('/engines/openai'), async ({ request }) => {
          const { base_url } = (await request.clone().json()) as { base_url: string }
          if (base_url === FIRST || overrides.length > 0) return
          sent.push(base_url)
          await held
        }),
        http.put(url('/engines/openai/key'), async ({ request }) => {
          sent.push(await request.clone().json())
        }),
      )
      await user.click(await screen.findByRole('radio', { name: OPENAI }))
      await user.click(screen.getByRole('button', { name: 'Another service' }))
      await user.type(screen.getByLabelText('Address'), `${FIRST}{Enter}`)
      await waitFor(() => expect(screen.getByLabelText('API key')).toBeEnabled())
      return { db, user, arrive, sent }
    }
  })

  it('keeps the name that was given to another service when its address changes', async () => {
    const { db, user } = renderApp('firstrun', '#/')
    await user.click(await screen.findByRole('radio', { name: OPENAI }))
    await user.click(screen.getByRole('button', { name: 'Another service' }))
    await user.type(screen.getByLabelText('Address'), 'http://localhost:8080/v1{Enter}')
    await waitFor(() => expect(db.engines.openai.baseUrl).toBe('http://localhost:8080/v1'))
    await user.type(screen.getByLabelText('Display name'), 'The bakery{Enter}')
    await waitFor(() => expect(db.engines.openai.name).toBe('The bakery'))
    await user.type(screen.getByLabelText('Address'), '{Control>}a{/Control}http://localhost:9090/v1{Enter}')
    await waitFor(() => expect(db.engines.openai).toMatchObject({ baseUrl: 'http://localhost:9090/v1', name: 'The bakery' }))
  })

  it('knows a service by its address, also when a slash too much was typed', async () => {
    const { user } = renderApp('firstrun', '#/')
    await user.click(await screen.findByRole('radio', { name: OPENAI }))
    const typeAddress = async () => {
      await user.click(screen.getByRole('button', { name: 'Another service' }))
      await user.type(screen.getByLabelText('Address'), '{Control>}a{/Control}https://api.openai.com/v1/{Enter}')
      await waitFor(() => expect(screen.getByRole('button', { name: 'OpenAI' })).toHaveAttribute('aria-pressed', 'true'))
    }
    await typeAddress()
    // Once more, when it is that service already.
    await typeAddress()
  })

  it('asks a new service for its models only when the list is opened', async () => {
    const asked: string[] = []
    const { db, user } = renderApp(
      'default',
      '#/settings',
      http.get(url('/engines/openai/models'), () => {
        asked.push(db.engines.openai.baseUrl)
      }),
    )
    await card('llm.example.test')
    await user.click(modelField())
    await screen.findByRole('listbox', { name: 'Models' })
    await user.keyboard('{Escape}')
    const address = screen.getByLabelText('Address')
    await user.clear(address)
    await user.type(address, 'http://localhost:8080/v1{Enter}')
    await waitFor(() => expect(db.engines.openai.baseUrl).toBe('http://localhost:8080/v1'))
    await screen.findByRole('region', { name: /localhost/ })
    expect(asked).toEqual(['https://llm.example.test/v1'])
  })

  it('does not ask for a failed list by itself when the app reaches its service again', async () => {
    let away = false
    let refused = 0
    const asked = { models: 0, setup: 0 }
    const { user } = renderApp(
      'default',
      '#/settings',
      http.get(url('/events/state'), () => {
        if (!away) return
        refused++
        return HttpResponse.error()
      }),
      http.get(url('/setup'), () => {
        asked.setup++
        return HttpResponse.error()
      }),
      http.get(url('/engines/openai/models'), () => {
        asked.models++
        return HttpResponse.error()
      }),
    )
    await card('llm.example.test')
    await user.click(modelField())
    await screen.findByText(/^No list of models: /)
    const before = { ...asked }
    away = true
    await waitFor(() => expect(refused).toBeGreaterThan(0), { timeout: 5000 })
    away = false
    // What the page asks for by itself is asked again.
    await waitFor(() => expect(asked.setup).toBeGreaterThan(before.setup))
    await delay(200)
    expect(asked.models).toBe(before.models)
  })

  it('lists the models when the field is opened, and saves the one picked', async () => {
    const { db, user } = renderApp('default', '#/settings')
    db.engines.claudeApi.keySet = true
    await card('Claude (API key)')
    await screen.findByText('A key is saved.')
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
    await user.click(modelField())
    const list = await screen.findByRole('listbox', { name: 'Models' })
    const options = within(list).getAllByRole('option')
    expect(options[0]).toHaveTextContent('Claude Sonnet 5.6 Recommended claude-sonnet-5-6')
    expect(options[0]).toHaveAttribute('aria-selected', 'true')
    await user.click(within(list).getByRole('option', { name: /Opus/ }))
    await waitFor(() => expect(db.engines.claudeApi.model).toBe('claude-opus-5-6'))
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
    expect(modelField()).toHaveValue('claude-opus-5-6')
  })

  it('searches the models by typing, picks with the keyboard and takes the size the service says', async () => {
    const { db, user } = renderApp('default', '#/settings')
    await card('llm.example.test')
    await user.click(modelField())
    await screen.findByRole('listbox', { name: 'Models' })
    await user.clear(modelField())
    await user.type(modelField(), 'small{ArrowDown}{Enter}')
    await waitFor(() => expect(db.engines.openai).toMatchObject({ model: 'example-small', contextTokens: 16_000 }))
  })

  it('still takes a typed name when the list fails', async () => {
    const { db, user } = renderApp('default', '#/settings')
    db.engines.noModels.openai = 'llm.example.test has no list of models at this address (HTTP 404).'
    await card('llm.example.test')
    await user.click(modelField())
    expect(await screen.findByText(/^No list of models: .*You can type the model's name instead\.$/)).toBeInTheDocument()
    await user.clear(modelField())
    await user.type(modelField(), 'my-model{Enter}')
    await waitFor(() => expect(db.engines.openai).toMatchObject({ model: 'my-model', contextTokens: 32768 }))
  })

  it('leaves the old model behind when another service is chosen, and warns about the key first', async () => {
    const { db, user } = renderApp('default', '#/settings')
    const section = await card('llm.example.test')
    expect(within(section).getByText(/Choosing another service removes the key saved here/)).toBeInTheDocument()
    await user.click(within(section).getByRole('button', { name: 'Groq' }))
    await waitFor(() => expect(db.engines.openai).toMatchObject({ name: 'Groq', model: '', keySet: false }))
    await user.click(await screen.findByRole('button', { name: 'Another service' }))
    const address = screen.getByLabelText('Address')
    await user.clear(address)
    await user.type(address, 'https://llm.example.test/v1{Enter}')
    await waitFor(() => expect(db.engines.openai).toMatchObject({ baseUrl: 'https://llm.example.test/v1', name: '' }))
  })

  it('does not carry the context size of a hosted service over to a program on this PC', async () => {
    const { db, user } = renderApp('default', '#/settings')
    db.engines.openai.contextTokens = 200_000
    const section = await card('llm.example.test')
    await user.click(within(section).getByRole('button', { name: /^LM Studio/ }))
    const local = await screen.findByRole('region', { name: 'LM Studio' })
    await waitFor(() => expect(within(local).getByLabelText('Context size (tokens)')).toHaveValue('32768'))
  })

  it('looks for Ollama again on request', async () => {
    const { db, user } = renderApp('firstrun', '#/')
    await user.click(await screen.findByRole('radio', { name: 'Ollama on this PC' }))
    expect(screen.getByRole('link', { name: /^Open the download page/ })).toBeInTheDocument()
    db.engines.ollamaRunning = true
    await user.click(screen.getByRole('button', { name: 'Check again' }))
    await user.click(modelField())
    await user.click(await screen.findByRole('option', { name: /^qwen3:14b/ }))
    await waitFor(() => expect(db.settings.ollama_model).toBe('qwen3:14b'))
  })
})

describe('first-run setup', () => {
  it('lists the engines that need no other install first, and Ollama last as a separate install', async () => {
    renderApp('firstrun', '#/')
    const choices = await screen.findAllByRole('radio')
    const names = ['Claude (API key)', 'OpenAI or another service', 'Ollama on this PC']
    expect(choices).toHaveLength(names.length)
    names.forEach((name, i) => expect(choices[i]).toHaveAccessibleName(name))
    expect(choices.at(-1)).toHaveAccessibleDescription(/Needs a separate install/)
  })

  it('reminds a new user to tell participants and to check what the employer allows', async () => {
    renderApp('firstrun', '#/')
    await screen.findByRole('heading', { name: 'Choose a summary engine', level: 1 })
    expect(screen.getByText(/tell the other participants that the meeting is recorded/)).toBeVisible()
    expect(screen.getByText(/check what your employer allows/)).toBeVisible()
  })

  it('sets up a chosen engine and finishes', async () => {
    const { db, user } = renderApp('firstrun', '#/')
    const heading = await screen.findByRole('heading', { name: 'Choose a summary engine', level: 1 })
    await waitFor(() => expect(heading).toHaveFocus())
    expect(screen.queryByText(/Your meetings will appear here/)).not.toBeInTheDocument()

    await user.click(screen.getByRole('radio', { name: 'Claude (API key)' }))
    const finish = screen.getByRole('button', { name: 'Finish' })
    // Focusable while it cannot act, so the note saying why can be reached.
    expect(finish).toHaveAttribute('aria-disabled', 'true')
    expect(finish).toHaveAccessibleDescription('Finish is possible once Claude (API key) is ready.')
    await user.click(finish)
    expect(db.engines.setupDone).toBe(false)
    expect(screen.getByRole('heading', { name: 'Set up Claude (API key)' })).toBeInTheDocument()
    await user.type(screen.getByLabelText('API key'), FAKE_KEY)
    await user.click(screen.getByRole('button', { name: 'Save key' }))
    await waitFor(() => expect(finish).not.toHaveAttribute('aria-disabled'))
    expect(document.body.innerHTML).not.toContain(FAKE_KEY)

    await user.click(finish)
    // The first home page, not a bare line: it says setup is done and offers the first recording.
    const welcome = await screen.findByRole('heading', { name: 'Welcome to AfterWords', level: 1 })
    await waitFor(() => expect(welcome).toHaveFocus())
    expect(screen.getByText('Setup is done')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Record your first meeting' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Choose a summary engine' })).not.toBeInTheDocument()
    expect(db.engines.setupDone).toBe(true)
    expect(db.settings.default_engine).toBe('claude_api')
  })

  it('shows why the service would not finish', async () => {
    const { db, user } = renderApp('firstrun', '#/')
    await user.click(await screen.findByRole('radio', { name: 'Claude (API key)' }))
    await user.type(screen.getByLabelText('API key'), FAKE_KEY)
    await user.click(screen.getByRole('button', { name: 'Save key' }))
    const finish = screen.getByRole('button', { name: 'Finish' })
    await waitFor(() => expect(finish).not.toHaveAttribute('aria-disabled'))
    db.engines.claudeApi.keySet = false
    await user.click(finish)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Not finished: Claude (API key) is not ready: No Claude API key is set.',
    )
    expect(db.engines.setupDone).toBe(false)
  })

  it('can be put off for this run, and recording still works', async () => {
    const { db, user } = renderApp('firstrun', '#/')
    await user.click(await screen.findByRole('button', { name: 'Set up later' }))
    expect(screen.queryByRole('heading', { name: 'Choose a summary engine' })).not.toBeInTheDocument()
    expect(screen.getByText('Summaries need an engine. Set one up in Settings when you are ready.')).toHaveFocus()
    expect(db.engines.setupDone).toBe(false)
    expect(localStorage).toHaveLength(0)
    expect(screen.getByRole('heading', { name: 'Welcome to AfterWords', level: 1 })).toBeInTheDocument()
    const menu = screen.getByRole('navigation', { name: 'Meetings and settings' })
    await user.click(await within(menu).findByRole('button', { name: 'New recording' }))
    await waitFor(() => expect(db.recording).not.toBeNull())
  })

  it('points from the welcome page to the engine settings after Set up later', async () => {
    const { user } = renderApp('firstrun', '#/')
    await user.click(await screen.findByRole('button', { name: 'Set up later' }))
    await user.click(screen.getByRole('button', { name: 'Set up an engine' }))
    // Engines are the first section of Settings, so the address is Settings' own.
    await waitFor(() => expect(document.getElementById('engines')).toBeInTheDocument())
  })

  it('is not shown once setup is done', async () => {
    renderApp('empty', '#/')
    expect(await screen.findByText(/Your meetings will appear here/)).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Choose a summary engine' })).not.toBeInTheDocument()
  })
})

describe('first-run setup, more', () => {
  it('never shows the empty meetings page while the setup state loads', async () => {
    let flashed = false
    const watch = new MutationObserver(() => {
      if (document.body.textContent.includes('Your meetings will appear here')) flashed = true
    })
    watch.observe(document.body, { childList: true, subtree: true, characterData: true })
    renderApp('firstrun', '#/')
    await screen.findByRole('heading', { name: 'Choose a summary engine', level: 1 })
    watch.disconnect()
    expect(flashed).toBe(false)
  })

  it('asks before a retry when where the text goes could not be checked', async () => {
    const { user, db } = renderApp('default', '#/meetings/13', http.get(url('/engines'), () => HttpResponse.json({ detail: 'broken' }, { status: 500 })))
    const failed = db.jobs.find((j) => j.meeting_id === 13 && j.kind === 'compare')
    if (failed) failed.engine = 'openai'
    await openTab(user, /^Combined summary/)
    await user.click(await screen.findByRole('button', { name: 'Retry' }))
    expect(screen.getByRole('dialog', { name: /^Compare with/ })).toHaveTextContent(/are sent to the cloud to write the comparison/)
    expect(db.jobs.filter((j) => j.meeting_id === 13 && j.kind === 'compare')).toHaveLength(1)
  })

  it('says on the meeting that where the text goes could not be checked', async () => {
    renderApp('default', '#/meetings/3', http.get(url('/engines'), () => HttpResponse.json({ detail: 'broken' }, { status: 500 })))
    expect(await screen.findByText('Where the text goes could not be checked.')).toBeInTheDocument()
  })
})

describe('a newer Claude model', () => {
  const offer = () => screen.findByRole('region', { name: 'Claude Sonnet 5.6 is available' })
  const gone = () =>
    waitFor(() => expect(screen.queryByRole('region', { name: 'Claude Sonnet 5.6 is available' })).not.toBeInTheDocument())

  function renderWith(model: string, engine: 'claude_api' | 'ollama' = 'claude_api', ...overrides: Handlers) {
    const view = renderApp('default', '', ...overrides)
    view.db.engines.claudeApi = { model, keySet: true }
    view.db.settings = { ...view.db.settings, default_engine: engine }
    return view
  }

  it('is offered to someone on Sonnet 5.5 and used after a yes', async () => {
    const { db, user } = renderWith('claude-sonnet-5-5')
    expect(await offer()).toHaveTextContent('at the same price per token')
    expect(db.engines.claudeApi.model).toBe('claude-sonnet-5-5')
    await user.click(within(await offer()).getByRole('button', { name: 'Switch' }))
    await gone()
    expect(db.engines.claudeApi.model).toBe('claude-sonnet-5-6')
    expect(screen.getByText('Claude Sonnet 5.6 writes your summaries now.')).toBeInTheDocument()
  })

  it('can be refused, and the refusal is saved', async () => {
    const { db, user } = renderWith('claude-sonnet-5-5')
    await user.click(within(await offer()).getByRole('button', { name: 'Keep Sonnet 5.5' }))
    await gone()
    expect(db.engines.claudeApi).toMatchObject({ model: 'claude-sonnet-5-5', declinedModel: 'claude-sonnet-5-6' })
  })

  it('stays when the answer could not be saved', async () => {
    const { user } = renderWith(
      'claude-sonnet-5-5',
      'claude_api',
      http.patch(url('/engines/:name'), () => HttpResponse.json({ detail: 'The disk is full.' }, { status: 500 })),
    )
    await user.click(within(await offer()).getByRole('button', { name: 'Switch' }))
    expect(await within(await offer()).findByRole('alert')).toHaveTextContent('Not saved: ')
  })

  it.each([
    ['claude-sonnet-5-6', 'claude_api'],
    ['claude-opus-5-5', 'claude_api'],
    ['claude-sonnet-5-5', 'ollama'],
  ] as const)('is not offered with %s when %s writes the summaries', async (model, engine) => {
    const { client } = renderWith(model, engine)
    await waitFor(() => {
      expect(client.getQueryData(['engines'])).toBeDefined()
      expect(client.getQueryData(['settings'])).toBeDefined()
    })
    expect(screen.queryByRole('region', { name: 'Claude Sonnet 5.6 is available' })).not.toBeInTheDocument()
  })
})

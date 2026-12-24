import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { QueryClient } from '@tanstack/react-query'
import { delay, http, HttpResponse } from 'msw'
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

const WAIT = { timeout: 4000 }
const FAKE_KEY = 'fake-test-key-0000'

// Settings show one engine at a time: the one picked in the Engine list.
const card = async (name: string) => {
  const list = await screen.findByLabelText('Engine', { selector: 'select' }, WAIT)
  const option = within(list)
    .getAllByRole<HTMLOptionElement>('option')
    .find((o) => o.textContent.startsWith(name))
  if (!option) throw new Error(`no engine ${name}`)
  fireEvent.change(list, { target: { value: option.value } })
  return screen.findByRole('region', { name }, WAIT)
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
    await screen.findByRole('heading', { level: 1, name: /^Weekly sync/ }, WAIT)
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
  it('names the host of a hosted general engine in the meeting', async () => {
    const { db } = renderApp('default', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (meeting) meeting.engine = 'openai'
    expect(await screen.findByText('Sent to llm.example.test', undefined, WAIT)).toBeInTheDocument()
  })

  it('says nothing leaves the PC for the general engine pointed at this PC', async () => {
    const { db, user } = renderApp('localgeneral', '#/meetings/1')
    const meeting = db.meetings.find((m) => m.id === 1)
    if (meeting) meeting.engine = 'openai'
    await screen.findByRole('heading', { level: 1, name: /^Weekly sync/ }, WAIT)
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
    const { db, client, user } = renderApp('default', '#/settings')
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
    expect(await within(section).findByText('Works (1.2 s).', undefined, WAIT)).toBeInTheDocument()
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
    expect(await within(section).findByText(shown, undefined, WAIT)).toBeInTheDocument()
    expect(within(section).getByRole('button', { name: 'Test' })).toBeInTheDocument()
    expect(order).toEqual(failure ? ['saved'] : ['saved', 'tested'])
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

describe('the steps and the models of a service', () => {
  const OPENAI = 'OpenAI or another service'
  const modelField = () => screen.getByRole('combobox', { name: 'Model' })

  it('gives the steps for a Claude key with a link to each page, folded away once a key is saved', async () => {
    const { user } = renderApp('firstrun', '#/')
    await user.click(await screen.findByRole('radio', { name: 'Claude (API key)' }, WAIT))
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
    await user.click(await screen.findByRole('radio', { name: OPENAI }, WAIT))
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
    await user.click(await screen.findByRole('radio', { name: 'Claude (API key)' }, WAIT))
    await user.type(screen.getByLabelText('API key'), FAKE_KEY)
    await user.click(screen.getByRole('button', { name: 'Save key' }))
    expect(await screen.findByText(/^Key saved, but the check failed: Claude: the key was refused/)).toBeInTheDocument()
    expect(screen.getAllByText(/the key was refused/)).toHaveLength(1)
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
    await user.click(await screen.findByRole('radio', { name: OPENAI }, WAIT))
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
    const local = await screen.findByRole('region', { name: 'LM Studio' }, WAIT)
    await waitFor(() => expect(within(local).getByLabelText('Context size (tokens)')).toHaveValue('32768'))
  })

  it('looks for Ollama again on request', async () => {
    const { db, user } = renderApp('firstrun', '#/')
    await user.click(await screen.findByRole('radio', { name: 'Ollama on this PC' }, WAIT))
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
    const choices = await screen.findAllByRole('radio', undefined, WAIT)
    const names = ['Claude (API key)', 'OpenAI or another service', 'Ollama on this PC']
    expect(choices).toHaveLength(names.length)
    names.forEach((name, i) => expect(choices[i]).toHaveAccessibleName(name))
    expect(choices.at(-1)).toHaveAccessibleDescription(/Needs a separate install/)
  })

  it('reminds a new user to tell participants and to check what the employer allows', async () => {
    renderApp('firstrun', '#/')
    await screen.findByRole('heading', { name: 'Choose a summary engine', level: 1 }, WAIT)
    expect(screen.getByText(/tell the other participants that the meeting is recorded/)).toBeVisible()
    expect(screen.getByText(/check what your employer allows/)).toBeVisible()
  })

  it('sets up a chosen engine and finishes', async () => {
    const { db, user } = renderApp('firstrun', '#/')
    const heading = await screen.findByRole('heading', { name: 'Choose a summary engine', level: 1 }, WAIT)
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
    await user.click(await screen.findByRole('radio', { name: 'Claude (API key)' }, WAIT))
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
    await user.click(await screen.findByRole('button', { name: 'Set up later' }, WAIT))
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
    await user.click(await screen.findByRole('button', { name: 'Set up later' }, WAIT))
    await user.click(screen.getByRole('button', { name: 'Set up an engine' }))
    // Engines are the first section of Settings, so the address is Settings' own.
    await waitFor(() => expect(document.getElementById('engines')).toBeInTheDocument())
  })

  it('is not shown once setup is done', async () => {
    renderApp('empty', '#/')
    expect(await screen.findByText(/Your meetings will appear here/, undefined, WAIT)).toBeInTheDocument()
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
    await screen.findByRole('heading', { name: 'Choose a summary engine', level: 1 }, WAIT)
    watch.disconnect()
    expect(flashed).toBe(false)
  })

  it('says on the meeting that where the text goes could not be checked', async () => {
    renderApp('default', '#/meetings/3', http.get(url('/engines'), () => HttpResponse.json({ detail: 'broken' }, { status: 500 })))
    expect(await screen.findByText('Where the text goes could not be checked.', undefined, WAIT)).toBeInTheDocument()
  })
})

describe('a newer Claude model', () => {
  const offer = () => screen.findByRole('region', { name: 'Claude Sonnet 5.6 is available' }, WAIT)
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
    }, WAIT)
    expect(screen.queryByRole('region', { name: 'Claude Sonnet 5.6 is available' })).not.toBeInTheDocument()
  })
})

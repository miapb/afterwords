import { createServer, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'

export const SUMMARY = `## Summary
The team went through the bakery opening.

## Decisions
- Open on 12 January.

## Action items
- Call the oven supplier - me - 2027-01-04
- Order the flour - Speaker 1 - not stated
`
export const TITLE = 'Bakery opening in Bergen'
/** The transcript lines for the decision and the two tasks above: no line shows the last one. */
const LINES = '1: 2, 3\n2: 1\n3: 0'

interface Question {
  model: string
  max_tokens?: number
  max_completion_tokens?: number
  messages: { role: string; content: string }[]
}

/** What a model that thinks before it writes spends first; a lower limit leaves nothing for the answer. */
const THINKING_TOKENS = 900

/**
 * Stands in for a summary service: an OpenAI-compatible server on this PC that always gives the same
 * answers. It keeps what it was asked, so a test can check what the app sends out.
 */
export class SummaryService {
  readonly asked: Question[] = []
  /** What it answers when it is asked for a summary. */
  summary = SUMMARY
  /** Set to answer with this HTTP status instead, as a service that is down or refuses the key. */
  failWith: number | null = null
  /** Set to end the answer half-way, as a service does at its length limit. */
  cutOff = false
  #server: Server

  private constructor(server: Server) {
    this.#server = server
  }

  get url() {
    return `http://127.0.0.1:${(this.#server.address() as AddressInfo).port}/v1`
  }

  static async start() {
    const server = createServer((request, response) => {
      let body = ''
      request.on('data', (chunk: Buffer) => (body += chunk.toString()))
      request.on('end', () => {
        const [status, answer] = service.#answer(request.url ?? '', body)
        response.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(answer))
      })
    })
    const service = new SummaryService(server)
    await new Promise<void>((ready) => server.listen(0, '127.0.0.1', ready))
    return service
  }

  stop() {
    this.#server.closeAllConnections()
    this.#server.close()
  }

  #answer(url: string, body: string): [number, unknown] {
    if (this.failWith !== null) return [this.failWith, { error: { message: 'invented fault' } }]
    if (url.endsWith('/models')) return [200, { data: [{ id: 'invented' }, { id: 'invented-large' }] }]
    // As LM Studio and others do when the app asks whether they are Ollama.
    if (!url.endsWith('/chat/completions')) return [404, { error: { message: 'no such address' } }]
    const question = JSON.parse(body) as Question
    this.asked.push(question)
    const limit = question.max_tokens ?? question.max_completion_tokens ?? Infinity
    const system = question.messages[0]?.content ?? ''
    const text = /naming a meeting/.test(system) ? TITLE : /where in a meeting each note was said/.test(system) ? LINES : this.summary
    const cut = this.cutOff || limit < THINKING_TOKENS
    const content = !cut ? text : this.cutOff ? text.slice(0, 40) : ''
    return [
      200,
      {
        id: 'invented',
        object: 'chat.completion',
        model: question.model,
        choices: [{ index: 0, finish_reason: cut ? 'length' : 'stop', message: { role: 'assistant', content } }],
        usage: { prompt_tokens: 1339, completion_tokens: 950, total_tokens: 2289 },
      },
    ]
  }
}

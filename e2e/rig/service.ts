import { spawn, type ChildProcess } from 'node:child_process'
import { createWriteStream } from 'node:fs'
import { once } from 'node:events'
import { delimiter, join } from 'node:path'
import { createInterface } from 'node:readline'
import { E2E, PYTHON } from './paths.ts'

export interface Connection {
  baseUrl: string
  token: string
}

/** The service from the source, started and stopped the way the desktop shell does it. */
export class Service {
  readonly connection: Connection
  readonly process: ChildProcess
  /** When the last of its log is written. */
  readonly #logged: Promise<unknown>

  private constructor(process: ChildProcess, connection: Connection, logged: Promise<unknown>) {
    this.process = process
    this.connection = connection
    this.#logged = logged
  }

  static async start(folder: string, origin: string, env: NodeJS.ProcessEnv = {}) {
    const child = spawn(
      PYTHON,
      ['-m', 'meetingnotes.cli', 'serve', '--dev-origin', origin, '--exit-on-stdin-eof'],
      {
        stdio: ['pipe', 'pipe', 'pipe'],
        env: {
          ...process.env,
          MEETINGNOTES_DATA_DIR: join(folder, 'data'),
          MEETINGNOTES_TOKEN: undefined,
          ANTHROPIC_API_KEY: undefined,
          // Never a download in the middle of a test, and never the keys of an AfterWords in use.
          HF_HUB_OFFLINE: '1',
          PYTHONPATH: [join(E2E, 'rig', 'keys'), process.env.PYTHONPATH].filter(Boolean).join(delimiter),
          PYTHON_KEYRING_BACKEND: 'rig_keyring.FileKeyring',
          AFTERWORDS_TEST_KEYS: join(folder, 'keys.json'),
          ...env,
        },
      },
    )
    const log = createWriteStream(join(folder, 'service.log'), { flags: 'a' })
    child.stderr.pipe(log)
    const logged = once(log, 'close')
    const lines = createInterface({ input: child.stdout })
    const first = await Promise.race([
      once(lines, 'line').then(([line]) => String(line)),
      once(child, 'exit').then(([code]) => {
        throw new Error(`The service ended at once (exit code ${String(code)}), see service.log in ${folder}`)
      }),
    ])
    const { port, token } = JSON.parse(first) as { port: number; token: string }
    return new Service(child, { baseUrl: `http://127.0.0.1:${port}`, token }, logged)
  }

  /** As at Quit: the service saves what it is doing and ends by itself, or the shell ends it after a while. */
  async stop() {
    const { process } = this
    if (process.exitCode === null && process.signalCode === null) {
      const ended = once(process, 'exit')
      const late = setTimeout(() => process.kill('SIGKILL'), 20_000)
      process.stdin?.end()
      await ended
      clearTimeout(late)
    }
    await this.#logged
    if (process.exitCode !== 0) throw new Error(`The service did not end by itself (${String(process.signalCode ?? process.exitCode)}), see its log`)
  }

  /** Ends it at once, with the worker it started. */
  async kill() {
    const ended = once(this.process, 'exit')
    this.process.kill('SIGKILL')
    await ended
    await this.#logged
  }

  async call<T>(method: string, path: string, body?: unknown): Promise<T> {
    return call(this.connection, method, path, body)
  }
}

export async function call<T>(to: Connection, method: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(to.baseUrl + path, {
    method,
    headers: { Authorization: `Bearer ${to.token}`, 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(60_000),
  })
  const text = await response.text()
  if (!response.ok) throw new Error(`${method} ${path} answered ${response.status}: ${text.slice(0, 300)}`)
  return (text ? JSON.parse(text) : undefined) as T
}

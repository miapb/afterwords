import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, type Page } from '@playwright/test'
import { ALL_READ, App, NOTES_SEEN, prepareData, type Start } from './base-app.ts'
import { Service } from './service.ts'
import { desktopShell } from './shell.ts'
import type { SummaryService } from './summary-service.ts'

/** The built interface in a plain browser, with the service from the source and a stand-in for the desktop shell. */
export class BrowserApp extends App {
  readonly page: Page
  picks: string | null = null
  readonly opened: string[] = []
  #service: Service
  readonly #origin: string
  readonly #env: NodeJS.ProcessEnv

  private constructor(page: Page, folder: string, summaries: SummaryService, service: Service, origin: string, env: NodeJS.ProcessEnv) {
    super(folder, summaries)
    this.page = page
    this.#service = service
    this.#origin = origin
    this.#env = env
  }

  static async start(page: Page, folder: string, origin: string, summaries: SummaryService, start: Start, env: NodeJS.ProcessEnv) {
    prepareData(folder, summaries, start)
    const app = new BrowserApp(page, folder, summaries, await Service.start(folder, origin, env), origin, env)
    await page.exposeFunction('rigShell', (command: string, args: Record<string, unknown>) => app.#shell(command, args))
    await page.addInitScript(desktopShell)
    if (start !== 'new')
      await page.addInitScript(
        ([key, version]) => {
          // Only once: after that, what the page keeps itself counts.
          if (sessionStorage.getItem(key)) return
          sessionStorage.setItem(key, version)
          localStorage.setItem(key, version)
        },
        [NOTES_SEEN, ALL_READ] as const,
      )
    await page.goto(origin)
    await expect(page.getByRole('main').getByRole('heading').first()).toBeVisible()
    return app
  }

  connection() {
    return Promise.resolve(this.#service.connection)
  }

  async restart(whileClosed: () => void = () => undefined) {
    await this.#service.stop()
    whileClosed()
    this.#service = await Service.start(this.folder, this.#origin, this.#env)
    await this.page.reload()
  }

  async crash() {
    await this.#service.kill()
    this.#service = await Service.start(this.folder, this.#origin, this.#env)
    await this.page.reload()
  }

  async stop() {
    await this.#service.stop()
  }

  get log() {
    return readFileSync(join(this.folder, 'service.log'), 'utf8')
  }

  async #shell(command: string, args: Record<string, unknown>): Promise<unknown> {
    switch (command) {
      case 'connection':
        return this.#service.connection
      case 'service_status':
        return { state: 'running' }
      case 'restart_to_restore':
        // As the shell: the answer comes at once, and the page hears when the service is there again.
        void this.#restartForPage()
        return undefined
      case 'pick_folder':
      case 'pick_audio_file':
        return this.picks
      case 'open_page':
        this.opened.push(String(args.page))
        return undefined
      case 'check_for_update':
        return { state: 'up_to_date', current: 'test' }
      case 'test_versions':
        return { on: false, current: 'test' }
      case 'pending_update':
      case 'notes_flushed':
      case 'open_main':
        return null
      default:
        throw new Error(`The page asked the shell for "${command}", which the rig does not know. Add it to rig/browser-app.ts.`)
    }
  }

  async #restartForPage() {
    await this.#tell('service-status', { state: 'starting' })
    await this.#service.stop()
    this.#service = await Service.start(this.folder, this.#origin, this.#env)
    await this.#tell('service-status', { state: 'running' })
  }

  async #tell(event: string, payload: unknown) {
    await this.page.evaluate(
      ([name, value]) => (window as unknown as { rigEmit: (event: unknown, payload: unknown) => void }).rigEmit(name, value),
      [event, payload],
    )
  }
}

import { cpSync, mkdirSync, symlinkSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, type Page } from '@playwright/test'
import { MODELS, SEEDED } from './paths.ts'
import { call, type Connection } from './service.ts'
import type { SummaryService } from './summary-service.ts'

/**
 * What the app starts with: the invented meetings of seed.py, no meetings but the setup done, or nothing
 * at all, as after a new install.
 */
export type Start = 'meetings' | 'empty' | 'new'

/** Where the window remembers the version whose release notes were read (ui/src/lib/releaseNotes.ts). */
export const NOTES_SEEN = 'meetingnotes.notesSeen'

/**
 * Higher than any version. A test that starts with the setup done looks like an update to the app, and the notes
 * for it would cover the page, so they are read already.
 */
export const ALL_READ = '99.0.0'

/** AfterWords with a person in front of it: in a plain browser (browser-app.ts) or as installed (installed-app.ts). */
export abstract class App {
  readonly folder: string
  readonly summaries: SummaryService
  /** The window. The installed app has a new one after `restart` and `crash`. */
  abstract get page(): Page
  /** What the system's folder and file dialogs answer. */
  abstract get picks(): string | null
  abstract set picks(path: string | null)
  /** The pages the app opened in the person's browser. */
  abstract get opened(): string[]
  /** What the service wrote in its log. */
  abstract get log(): string

  constructor(folder: string, summaries: SummaryService) {
    this.folder = folder
    this.summaries = summaries
  }

  get data() {
    return join(this.folder, 'data')
  }

  abstract connection(): Promise<Connection>

  /** Quits the app and opens it again. */
  abstract restart(whileClosed?: () => void): Promise<void>

  /** The app ends without a word, as when the PC loses its power, and is opened again. */
  abstract crash(): Promise<void>

  abstract stop(): Promise<void>

  /** One call to the service, for what a test prepares or checks outside the window. */
  async api<T = unknown>(method: string, path: string, body?: unknown): Promise<T> {
    return call<T>(await this.connection(), method, path, body)
  }

  /** Opens a place in the app, such as '/action-items' or '/meetings/1'. */
  async go(place: string) {
    await this.page.evaluate((hash) => (window.location.hash = hash), `#${place}`)
  }

  /** Makes a series, with a type for its meetings by the name a person sees, such as "Standup". */
  async newSeries(name: string, type?: string) {
    const templates = type ? await this.api<{ id: number; kind: string; label: string }[]>('GET', '/templates') : []
    const found = templates.find((template) => template.kind === 'summary' && template.label === type)
    if (type && !found) throw new Error(`There is no meeting type "${type}"`)
    return this.api<{ id: number }>('POST', '/series', { name, type_id: found?.id })
  }

  /** Waits until no meeting is being worked on. */
  async idle() {
    await expect
      .poll(async () => (await this.api<{ jobs: unknown[] }>('GET', '/events/state')).jobs, { timeout: 50_000 })
      .toEqual([])
  }
}

/** The data folder of a test, before the app opens it. */
export function prepareData(folder: string, summaries: SummaryService, start: Start) {
  const data = join(folder, 'data')
  if (start === 'meetings') cpSync(SEEDED, data, { recursive: true })
  else mkdirSync(data, { recursive: true })
  // Nothing of the PC the tests run on: a port that no program uses, and a folder of the test.
  const apart = { ollama_url: 'http://127.0.0.1:9', logseq_api_url: 'http://127.0.0.1:9', export_dir: join(folder, 'exports') }
  const ready = { setup_done: true, default_engine: 'openai', openai_base_url: summaries.url, openai_model: 'invented' }
  writeFileSync(join(data, 'settings.json'), JSON.stringify(start === 'new' ? { ...apart, setup_done: false } : { ...apart, ...ready }))
  mkdirSync(MODELS, { recursive: true })
  symlinkSync(MODELS, join(data, 'models'), 'junction')
}

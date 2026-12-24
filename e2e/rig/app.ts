import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { test as base, expect, type Page } from '@playwright/test'
import { App, type Start } from './base-app.ts'
import { BrowserApp } from './browser-app.ts'
import { serveFiles } from './files.ts'
import { InstalledApp } from './installed-app.ts'
import { DIST, INSTALLED } from './paths.ts'
import { SummaryService } from './summary-service.ts'

export { App, type Start }

interface Fixtures {
  start: Start
  /** What the app finds in its environment besides what every test gives it. */
  env: NodeJS.ProcessEnv
  /** Faults that the page wrote down while the test ran. */
  faults: string[]
  summaries: SummaryService
  app: App
}

/** Writes down each fault of a page in `seen`. */
function watch(page: Page, seen: string[]) {
  page.on('pageerror', (error) => seen.push(`page: ${error.message}`))
  page.on('console', (message) => {
    // A refused request is written by the browser itself, and the tests ask for some.
    if (message.type() === 'error' && !message.text().startsWith('Failed to load resource')) {
      seen.push(`console: ${message.text()}`)
    }
  })
}

const common = base.extend<Omit<Fixtures, 'app'>>({
  start: ['meetings', { option: true }],
  env: async ({}, use) => use({}),
  viewport: { width: 1280, height: 820 },
  actionTimeout: 10_000,
  screenshot: 'only-on-failure',
  faults: async ({}, use) => use([]),
  summaries: async ({}, use) => {
    const summaries = await SummaryService.start()
    await use(summaries)
    summaries.stop()
  },
})

/** What Python writes on Windows when the page closes a connection before the answer is through, which browsers may do. */
const CLOSED_BY_THE_PAGE = /.*_call_connection_lost\(\)\r?\n.*handle: .*\r?\n.*exception ConnectionResetError\]/g
/** The moment in which the service takes no more questions, and what Python writes on Windows when the page still asks one. */
const CLOSING = /uvicorn\.error: Shutting down(?:(?!uvicorn\.error: Started server process)[^])*?uvicorn\.error: Waiting for application shutdown/g
const ASKED_TOO_LATE = [
  /.*_start_serving\.<locals>\.loop\(\).*\r?\n.*handle: .*\r?\n.*exception AssertionError\]/g,
  /.*_loop_reading\(\).*\r?\n.*handle: .*\r?\n.*exception h11\._util\.LocalProtocolError\]/g,
]
const withoutHarmless = (log: string) =>
  log.replace(CLOSED_BY_THE_PAGE, '').replace(CLOSING, (moment) => ASKED_TOO_LATE.reduce((rest, error) => rest.replace(error, ''), moment))

/** Gives the test the app, stops it, and looks for errors that the test did not expect. */
async function run(app: App, faults: string[], use: (app: App) => Promise<void>) {
  await use(app)
  try {
    await app.stop()
  } finally {
    await common.info().attach('service.log', { body: app.log, contentType: 'text/plain' })
  }
  expect(faults, 'errors in the page').toEqual([])
  expect(withoutHarmless(app.log), 'the service had an error that it did not expect').not.toMatch(/traceback/i)
}

const inBrowser = common.extend<{ app: App }, { ui: { origin: string } }>({
  ui: [
    async ({}, use) => {
      const files = await serveFiles(DIST)
      await use(files)
      files.stop()
    },
    { scope: 'worker' },
  ],
  app: async ({ page, ui, start, env, faults, summaries }, use, testInfo) => {
    watch(page, faults)
    await run(await BrowserApp.start(page, testInfo.outputPath('app'), ui.origin, summaries, start, env), faults, use)
  },
})

const asInstalled = common.extend<{ app: App }>({
  app: async ({ start, env, faults, summaries, viewport, colorScheme }, use, testInfo) => {
    const folder = testInfo.outputPath('app')
    mkdirSync(folder, { recursive: true })
    const app = await InstalledApp.start(folder, summaries, start, env, { viewport, colorScheme }, (page) => watch(page, faults))
    try {
      await run(app, faults, use)
    } finally {
      writeFileSync(join(folder, 'service.log'), app.log)
    }
  },
})

/** In a plain browser, or in the installed app when E2E_INSTALLED names its folder (e2e/windows/install.ps1 sets it). */
export const test = INSTALLED ? (asInstalled as unknown as typeof inBrowser) : inBrowser

export { expect }

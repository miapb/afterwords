import { execFileSync, spawn } from 'node:child_process'
import { closeSync, existsSync, openSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { chromium, expect, type Browser, type Page } from '@playwright/test'
import { ALL_READ, App, NOTES_SEEN, prepareData, type Start } from './base-app.ts'
import { E2E, INSTALLED } from './paths.ts'
import type { Connection } from './service.ts'
import type { SummaryService } from './summary-service.ts'

/** Where install.ps1 opens the app's window to the tests. */
const WINDOW = 'http://127.0.0.1:9333'
/** Where the shell and its web view keep their files. */
export const OWN = join(process.env.LOCALAPPDATA ?? '', 'app.afterwords.desktop')
const LOG = join(OWN, 'logs', 'meetingnotes.log')
/** What the window remembers, such as the width of the side menu. */
const PROFILE = join(OWN, 'EBWebView')
/** As install.ps1: Windows ends the session in at most this time, and stopping the service takes most of it. */
const QUIT_MS = 60_000

/** How a test wants the window to look. */
export interface Look {
  viewport: { width: number; height: number } | null
  colorScheme: 'light' | 'dark' | 'no-preference' | null | undefined
}

const desktop = (...args: string[]) => ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', join(E2E, 'windows', 'desktop.ps1'), ...args]

export function powershell(command: string) {
  const script = `$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'; ${command}\nexit 0`
  return execFileSync('powershell', ['-NoProfile', '-NonInteractive', '-Command', script], { encoding: 'utf8', timeout: 120_000 }).trim()
}

/** The processes of the app itself, without its service and its web view. */
export const appProcesses = () =>
  powershell(`(Get-Process afterwords -ErrorAction SilentlyContinue).Id -join ' '`).split(' ').filter(Boolean).map(Number)

/** When each process of the app began: Windows can give a new process the number of one that ended. */
export const appStarts = () =>
  powershell(`(Get-CimInstance Win32_Process | Where-Object Name -eq 'afterwords.exe').CreationDate.Ticks -join ' '`).split(' ').filter(Boolean)

/** The version that Windows shows in its list of apps. */
export const installedVersion = () =>
  powershell(`(Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\AfterWords').DisplayVersion`)

/** The title of the window that has the keyboard. */
export const windowInFront = () =>
  powershell(`$w = Add-Type -PassThru -Namespace Rig -Name Front -MemberDefinition '
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr window, System.Text.StringBuilder text, int size);'
    $text = New-Object System.Text.StringBuilder 256
    [void]$w::GetWindowText($w::GetForegroundWindow(), $text, 256)
    $text.ToString()`)

/** Whether Windows leaves a window out of a shared screen and of screenshots. */
export const keptOffSharedScreens = (title: string) =>
  powershell(`$w = Add-Type -PassThru -Namespace Rig -Name Shared -MemberDefinition '
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindow(string kind, string title);
    [DllImport("user32.dll")] public static extern bool GetWindowDisplayAffinity(IntPtr window, out uint affinity);'
    $affinity = [uint32]0
    [void]$w::GetWindowDisplayAffinity($w::FindWindow([NullString]::Value, '${title}'), [ref]$affinity)
    $affinity`) === '17' // WDA_EXCLUDEFROMCAPTURE

interface Invoke {
  __TAURI_INTERNALS__: { invoke: (command: string) => Promise<unknown>; metadata: { currentWindow: { label: string } } }
}

const ask = <T>(page: Page, command: string) =>
  page.evaluate((name) => (window as unknown as Invoke).__TAURI_INTERNALS__.invoke(name), command) as Promise<T>

/** The app as people get it: installed, in its own window, with its own service. Only on a machine install.ps1 prepared. */
export class InstalledApp extends App {
  readonly #env: NodeJS.ProcessEnv
  readonly #look: Look
  /** Is told of each page the app opens in its window. */
  readonly #watch: (page: Page) => void
  #browser: Browser | null = null
  #page: Page | null = null
  #process = 0
  #picks: string | null = null
  /** What earlier starts in this test wrote. */
  #logged = ''

  private constructor(folder: string, summaries: SummaryService, env: NodeJS.ProcessEnv, look: Look, watch: (page: Page) => void) {
    super(folder, summaries)
    this.#env = env
    this.#look = look
    this.#watch = watch
  }

  static async start(folder: string, summaries: SummaryService, start: Start, env: NodeJS.ProcessEnv, look: Look, watch: (page: Page) => void) {
    const app = new InstalledApp(folder, summaries, env, look, watch)
    prepareData(folder, summaries, start)
    // The web view of the test before ends a moment after its app.
    rmSync(PROFILE, { recursive: true, force: true, maxRetries: 20, retryDelay: 250 })
    rmSync(LOG, { force: true })
    try {
      await app.open()
      if (start !== 'new') await app.#knowsTheNews()
    } catch (error) {
      if (appProcesses().includes(app.process)) app.#kill()
      writeFileSync(join(folder, 'service.log'), app.log)
      throw error
    }
    return app
  }

  get page() {
    if (!this.#page) throw new Error('The app is closed')
    return this.#page
  }

  get process() {
    return this.#process
  }

  get picks() {
    return this.#picks
  }

  /** The dialogs are the real ones of Windows; desktop.ps1 types this path into them. */
  set picks(path: string | null) {
    this.#picks = path
    const file = join(this.folder, 'picks.txt')
    if (path === null) rmSync(file, { force: true })
    else writeFileSync(file, path)
  }

  get opened() {
    // The address is the last thing on the browser's command line; its helpers have other things there.
    const lines = powershell(`(Get-CimInstance Win32_Process | Where-Object Name -in 'msedge.exe', 'chrome.exe', 'firefox.exe').CommandLine -join "\`n"`)
    return lines.split('\n').flatMap((line) => /(https:\/\/[^\s"]+)"?\s*$/.exec(line)?.[1] ?? [])
  }

  async connection(): Promise<Connection> {
    let connection: Connection | null = null
    await expect
      .poll(async () => {
        const status = await ask<{ state: string; message?: string }>(this.page, 'service_status')
        if (status.state === 'failed') throw new Error(`The service failed: ${status.message}`)
        if (status.state === 'running') connection = await ask<Connection>(this.page, 'connection')
        return connection !== null
      }, { timeout: 60_000 })
      .toBe(true)
    return connection!
  }

  /** Starts the app, as from the Start menu. */
  async open() {
    if (existsSync(LOG)) {
      this.#logged = this.log
      rmSync(LOG)
    }
    const child = spawn(join(INSTALLED, 'afterwords.exe'), [], {
      stdio: 'ignore',
      env: { ...process.env, MEETINGNOTES_DATA_DIR: this.data, HF_HUB_OFFLINE: '1', ANTHROPIC_API_KEY: undefined, ...this.#env },
    })
    await this.attach(child.pid!)
  }

  /** See ALL_READ. */
  async #knowsTheNews() {
    await this.page.evaluate(([key, version]) => localStorage.setItem(key, version), [NOTES_SEEN, ALL_READ] as const)
    await this.page.reload()
    await this.connection()
    await expect(this.page.getByRole('main').getByRole('heading').first()).toBeVisible({ timeout: 30_000 })
  }

  /** Takes over the window of an app that runs already. */
  async attach(process: number) {
    this.#process = process
    // First of all, so that desktop.log also tells what is on the screen when the app does not start.
    const told = openSync(join(this.folder, 'desktop.log'), 'a')
    spawn('powershell', desktop('pick', String(process), join(this.folder, 'picks.txt')), { stdio: ['ignore', told, told] }).unref()
    closeSync(told)
    await expect(async () => {
      await this.#browser?.close()
      this.#browser = await chromium.connectOverCDP(WINDOW, { timeout: 5_000 })
      // The small windows show the same page under another name.
      this.#page = await this.window('main')
      expect(this.#page, 'the window of the app').not.toBeNull()
    }).toPass({ timeout: 60_000 })
    this.page.setDefaultTimeout(10_000)
    this.#watch(this.page)
    if (this.#look.viewport) await this.page.setViewportSize(this.#look.viewport)
    await this.page.emulateMedia({ colorScheme: this.#look.colorScheme })
    // What a page opens beside another depends on the width it starts with.
    await this.page.reload()
    await this.connection()
    await expect(this.page.getByRole('main').getByRole('heading').first()).toBeVisible({ timeout: 30_000 })
  }

  /** One of the app's windows by its name, such as the small one of a recording. Null when it is not there. */
  async window(label: 'main' | 'widget' | 'question') {
    const pages = this.#browser!.contexts().flatMap((context) => context.pages()).filter((page) => page.url().includes('tauri.localhost'))
    // One that closes at this moment has no name any more.
    const name = (page: Page) => page.evaluate(() => (window as unknown as Invoke).__TAURI_INTERNALS__.metadata.currentWindow.label).catch(() => null)
    const labels = await Promise.all(pages.map(name))
    return pages[labels.indexOf(label)] ?? null
  }

  async restart(whileClosed: () => void = () => undefined) {
    await this.quit()
    whileClosed()
    await this.open()
  }

  async crash() {
    await this.#leave()
    this.#kill()
    await this.ended()
    await this.open()
  }

  #kill() {
    execFileSync('taskkill', ['/F', '/T', '/PID', String(this.#process)], { stdio: 'ignore' })
  }

  async stop() {
    if (!appProcesses().includes(this.#process)) throw new Error('The app was not running at the end of the test')
    // The keys are in the password store of Windows, which the next test uses too.
    for (const name of ['openai', 'claude_api']) await this.api('DELETE', `/engines/${name}/key`)
    await this.quit()
  }

  /** Ends the app as Windows does at sign-out: it saves what it is doing and stops its service. */
  async quit() {
    const before = this.log
    await this.#leave()
    this.desktop('end-session')
    await this.ended()
    expect(this.log.slice(before.length), 'the app did not stop its service cleanly').toContain('service stopped cleanly')
  }

  /** Waits until the app has ended by itself. */
  async ended() {
    await this.#leave()
    await expect.poll(() => appProcesses().includes(this.#process), { timeout: QUIT_MS, intervals: [250] }).toBe(false)
    // Not the player of the tests (windows/play.py), which borrows the Python of the app.
    const left = () =>
      powershell(`(Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like '${INSTALLED}\\*' -and $_.CommandLine -notlike '*play.py*' }).Name -join ', '`)
    await expect.poll(left, { message: 'still running after the app ended', timeout: 10_000 }).toBe('')
  }

  /** What a person does outside the page, see windows/desktop.ps1. */
  desktop(what: 'end-session' | 'tray-quit' | 'question' | 'answer', ...args: string[]) {
    return execFileSync('powershell', desktop(what, String(this.#process), ...args), { encoding: 'utf8', timeout: 90_000 }).trim()
  }

  get log() {
    return this.#logged + (existsSync(LOG) ? readFileSync(LOG, 'utf8') : '')
  }

  /** Lets go of the window, which goes on. */
  async #leave() {
    await this.#browser?.close().catch(() => undefined)
    this.#browser = null
    this.#page = null
  }
}

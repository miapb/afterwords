import { spawn, type ChildProcess } from 'node:child_process'
import { readdirSync, readFileSync } from 'node:fs'
import { createInterface } from 'node:readline'

/** The parts of the app that run apart: the service, which records, its worker with the speech model, and the window. */
export const PARTS = ['service', 'worker', 'window'] as const
export type Part = (typeof PARTS)[number]
/** What the parts use of the memory, in MB, so many milliseconds after 1970. */
export type Use = { at: number } & Record<Part, number>

const PAGE_KB = 4
const EVERY_S = 10

/** Which part a process is, by its command line. On Windows the window is also the shell around it. */
function partOf(command: string): Part | undefined {
  if (/meetingnotes\.cli["\s]+worker/.test(command)) return 'worker'
  if (/meetingnotes\.cli["\s]+serve/.test(command)) return 'service'
  return /headless_shell|msedgewebview2|afterwords\.exe/i.test(command) ? 'window' : undefined
}

function add(processes: { command: string; mb: number }[]): Use {
  const use = { at: Date.now(), service: 0, worker: 0, window: 0 }
  for (const { command, mb } of processes) {
    const part = partOf(command)
    if (part) use[part] += mb
  }
  return use
}

function onLinux() {
  return readdirSync('/proc')
    .filter((name) => /^\d+$/.test(name))
    .flatMap((id) => {
      try {
        const command = readFileSync(`/proc/${id}/cmdline`, 'utf8').replaceAll('\0', ' ')
        return [{ command, mb: (Number(readFileSync(`/proc/${id}/statm`, 'utf8').split(' ')[1]) * PAGE_KB) / 1024 }]
      } catch {
        // It ended in between.
        return []
      }
    })
}

/**
 * One PowerShell for the whole time: starting one takes a slow computer seconds. It asks for what a part has taken and
 * not for what is in the memory just now, as Windows moves out what was not used for a while.
 */
const ON_WINDOWS = `while ($true) {
  $all = Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='msedgewebview2.exe' or Name='afterwords.exe'"
  ConvertTo-Json -Compress @($all | ForEach-Object { @{ command = "$($_.Name) $($_.CommandLine)"; mb = $_.PrivatePageCount / 1MB } })
  Start-Sleep ${EVERY_S}
}`

/** Notes every ten seconds how much memory the app uses. For a test that has the computer for itself. */
export class Memory {
  readonly used: Use[] = []
  #timer?: NodeJS.Timeout
  #shell?: ChildProcess

  constructor() {
    if (process.platform !== 'win32') {
      this.#timer = setInterval(() => this.used.push(add(onLinux())), EVERY_S * 1000)
      return
    }
    this.#shell = spawn('powershell', ['-NoProfile', '-NonInteractive', '-Command', ON_WINDOWS], { stdio: ['ignore', 'pipe', 'inherit'] })
    createInterface({ input: this.#shell.stdout! }).on('line', (line) => this.used.push(add(JSON.parse(line) as { command: string; mb: number }[])))
  }

  stop() {
    clearInterval(this.#timer)
    this.#shell?.kill()
  }
}

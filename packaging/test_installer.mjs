// Installs the built installer on this PC and checks that the app works, then does the same as an
// update of an older version with a meeting in it, and restores a backup in the updated app.
//
//     node packaging/test_installer.mjs <new setup.exe> <its version> <older setup.exe> [work folder]
//
// Only for a throwaway Windows machine such as a GitHub runner: it installs and removes AfterWords
// and deletes its data. It stops when AfterWords or its data is already there. The app's logs and
// pictures of its window are left in the work folder. Exits 1 at the first thing that is wrong.
import { execFileSync, spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { cpSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'

const [newSetup, newVersion, oldSetup, workArg] = process.argv.slice(2)
if (process.platform !== 'win32' || !newSetup || !newVersion || !oldSetup) {
  console.error('Usage, on Windows: node test_installer.mjs <new setup.exe> <version> <older setup.exe> [work folder]')
  process.exit(2)
}

const LOCAL = process.env.LOCALAPPDATA
const DATA = join(LOCAL, 'MeetingNotes')
// The app's own folder in both places Tauri uses: logs and the WebView2 profile, and settings.
const APP_FOLDERS = [LOCAL, process.env.APPDATA].map((dir) => join(dir, 'app.afterwords.desktop'))
const LOGS = join(APP_FOLDERS[0], 'logs')
const UNINSTALL_KEY = String.raw`HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\AfterWords`
const DEBUG_KEY = String.raw`HKLM:\Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments`
const DEBUG_PORT = 9333
const WORK = resolve(workArg ?? join(tmpdir(), 'afterwords-installer-test'))
const BACKUPS = `${WORK}-backups`

// What the service imports only when it needs it, so a start alone does not show that it is there.
const LAZY_IMPORTS = ['anthropic', 'huggingface_hub', 'keyring', 'openvino', 'openvino_genai', 'pyaudiowpatch',
  'sherpa_onnx', 'soundfile']

// The heading of the setup page (FirstRunSetup.tsx). The page only shows it once the service answered.
const FIRST_PAGE = 'Choose a summary engine'

// Non-ASCII on purpose: it must survive the update too.
const MEETING = { title: 'Installer test: blåbær and coffee' }
const NOTE = '# Kept by the update\n\n- Ærlig talt, this line must still be here'

const step = (text) => console.log(`==> ${text}`)

function check(ok, message) {
  if (!ok) throw new Error(message)
}

function powershell(script) {
  // Without the exit, an ignored error in the last line still makes PowerShell end with 1.
  const command = `$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'; ${script}\nexit 0`
  return execFileSync('powershell', ['-NoProfile', '-NonInteractive', '-Command', command], {
    encoding: 'utf8',
    timeout: 120_000,
  }).trim()
}

async function until(what, seconds, probe) {
  const end = Date.now() + seconds * 1000
  let last = 'no answer yet'
  while (Date.now() < end) {
    try {
      const value = await probe()
      if (value) return value
    } catch (e) {
      if (e.fatal) throw e
      last = e.message
    }
    await sleep(500)
  }
  throw new Error(`Waited ${seconds} s for ${what} (${last})`)
}

/** Where Windows says the app is installed, and which version; null when it is not. */
function installed() {
  const json = powershell(`$entry = Get-ItemProperty '${UNINSTALL_KEY}' -ErrorAction SilentlyContinue
    if ($entry) { $entry | Select-Object InstallLocation, DisplayVersion, UninstallString | ConvertTo-Json }`)
  if (!json) return null
  const entry = JSON.parse(json)
  const bare = (path) => path.replace(/^"|"$/g, '')
  return { dir: bare(entry.InstallLocation), version: entry.DisplayVersion, uninstaller: bare(entry.UninstallString) }
}

function install(setup) {
  step(`Installing ${setup}`)
  execFileSync(setup, ['/S'], { timeout: 600_000 })
  const app = installed()
  check(app, 'The installer ended without an error, but Windows does not list AfterWords as installed')
  console.log(`    ${app.version} in ${app.dir}`)
  return app
}

/** Runs a script in the app's own page and gives back what it returns. */
async function inPage(script) {
  const pages = await (await fetch(`http://127.0.0.1:${DEBUG_PORT}/json`)).json()
  const page = pages.find((p) => p.type === 'page' && p.url.includes('tauri.localhost'))
  check(page, 'the app window has no page yet')
  return devtools(page, 'Runtime.evaluate', {
    expression: `(async () => { ${script} })()`,
    awaitPromise: true,
    returnByValue: true,
  }).then((answer) => {
    check(!answer.exceptionDetails, answer.exceptionDetails?.exception?.description ?? 'the page script failed')
    return answer.result.value
  })
}

function devtools(page, method, params) {
  return new Promise((done, failed) => {
    const socket = new WebSocket(page.webSocketDebuggerUrl)
    const timer = setTimeout(() => finish(failed, new Error(`${method} got no answer`)), 20_000)
    const finish = (how, value) => {
      clearTimeout(timer)
      socket.close()
      how(value)
    }
    socket.onerror = () => finish(failed, new Error('could not reach the app window'))
    socket.onopen = () => socket.send(JSON.stringify({ id: 1, method, params }))
    socket.onmessage = ({ data }) => {
      const answer = JSON.parse(data)
      if (answer.id !== 1) return
      if (answer.error) finish(failed, new Error(answer.error.message))
      else finish(done, answer.result)
    }
  })
}

async function picture(name) {
  const pages = await (await fetch(`http://127.0.0.1:${DEBUG_PORT}/json`)).json()
  const page = pages.find((p) => p.type === 'page')
  const { data } = await devtools(page, 'Page.captureScreenshot', { format: 'png' })
  writeFileSync(join(WORK, `${name}.png`), Buffer.from(data, 'base64'))
}

/** Starts the installed app and waits until its window is connected to its service. */
async function start(app) {
  step(`Starting AfterWords ${app.version}`)
  // Offline for the model downloads: a meeting with audio then fails at once instead of fetching the
  // speech model, and keeps its audio.
  const env = { ...process.env, HF_HUB_OFFLINE: '1' }
  const child = spawn(join(app.dir, 'afterwords.exe'), [], { stdio: 'ignore', env })
  running = child
  return { child, api: await connect(child) }
}

/** Waits until the window is connected to a service that works, and gives a way to call it. */
async function connect(child) {
  const connection = await until('the service to be ready', 180, async () => {
    if (child.exitCode !== null) throw fatal(`The app ended by itself (exit code ${child.exitCode})`)
    const answer = await inPage(`
      const ask = (command) => window.__TAURI_INTERNALS__.invoke(command)
      const status = await ask('service_status')
      return { status, connection: status.state === 'running' ? await ask('connection') : null }`)
    if (answer.status.state === 'failed') throw fatal(`The service failed: ${answer.status.message}`)
    return answer.connection
  })
  const api = async (method, path, body) => {
    const response = await fetch(connection.baseUrl + path, {
      method,
      headers: { Authorization: `Bearer ${connection.token}`, 'Content-Type': 'application/json' },
      body: body && JSON.stringify(body),
      signal: AbortSignal.timeout(30_000),
    })
    const text = await response.text()
    check(response.ok, `${method} ${path} answered ${response.status}: ${text}`)
    return text && JSON.parse(text)
  }
  await until('the service and its worker', 60, async () => {
    const health = await api('GET', '/health')
    check(health.worker, 'the worker is not running')
    return health.status === 'ok'
  })
  console.log(`    the service answers at ${connection.baseUrl}`)
  return api
}

/** The page shows `text`, not only a window that opened. */
async function shows(text) {
  let seen = ''
  try {
    await until(`the window to show "${text}"`, 60, async () => {
      seen = await inPage('return document.body.innerText')
      return seen.includes(text)
    })
  } catch (e) {
    throw new Error(`${e.message}. The window shows: ${JSON.stringify(seen.slice(0, 500))}`)
  }
  console.log(`    the window shows "${text}"`)
}

/**
 * Ends the app the way Windows does when the person signs out: the app stops its service and exits.
 * Quit itself is only in the tray menu, which a script cannot reach.
 */
async function quit(app, child) {
  step('Quitting')
  powershell(`Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class Windows {
  delegate bool Each(IntPtr window, IntPtr unused);
  [DllImport("user32.dll")] static extern bool EnumWindows(Each each, IntPtr unused);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
  [DllImport("user32.dll")] static extern IntPtr SendMessageTimeoutW(IntPtr window, uint message, IntPtr w, IntPtr l,
    uint flags, uint milliseconds, out IntPtr result);
  public static void EndSession(uint wanted) {
    EnumWindows((window, unused) => {
      uint process; IntPtr result;
      GetWindowThreadProcessId(window, out process);
      // WM_ENDSESSION, "the session is ending"
      if (process == wanted) SendMessageTimeoutW(window, 0x16, (IntPtr)1, IntPtr.Zero, 0, 40000, out result);
      return true;
    }, IntPtr.Zero);
  }
}
'@
[Windows]::EndSession(${child.pid})`)
  await until('the app to end', 40, () => child.exitCode !== null)
  running = null
  check(child.exitCode === 0, `The app ended with exit code ${child.exitCode}`)
  const left = powershell(`@(Get-Process | Where-Object { $_.Path -like '${app.dir}\\*' }).Name -join ', '`)
  check(!left, `Still running after the app ended: ${left}`)
  // An app that had to kill its service also ends, but may lose what was being saved.
  check(log().includes('service stopped cleanly'), 'The app did not stop its service cleanly')
}

function checkImports(app) {
  step('Loading the parts that are only used later')
  const python = join(app.dir, 'runtime', 'python.exe')
  const code = `import importlib\nfor name in ${JSON.stringify(LAZY_IMPORTS)}:\n    importlib.import_module(name)`
  execFileSync(python, ['-I', '-B', '-c', code], { stdio: ['ignore', 'inherit', 'inherit'], timeout: 180_000 })
}

async function uninstall(app) {
  step('Uninstalling')
  execFileSync(app.uninstaller, ['/S'], { timeout: 300_000 })
  // The uninstaller goes on in a copy of itself after the first process has ended.
  await until('the app folder to go', 120, () => !existsSync(app.dir) && !installed())
  check(existsSync(DATA), 'Uninstalling removed the meetings')
}

/** Three seconds of a made-up tone, as 16 kHz mono WAV. */
function tone() {
  const rate = 16_000
  const samples = Int16Array.from({ length: 3 * rate }, (_, i) => 8000 * Math.sin((2 * Math.PI * 440 * i) / rate))
  const header = Buffer.alloc(44)
  header.write('RIFF', 0)
  header.writeUInt32LE(36 + samples.byteLength, 4)
  header.write('WAVEfmt ', 8)
  header.writeUInt32LE(16, 16)
  header.writeUInt16LE(1, 20) // PCM
  header.writeUInt16LE(1, 22) // one channel
  header.writeUInt32LE(rate, 24)
  header.writeUInt32LE(2 * rate, 28)
  header.writeUInt16LE(2, 32)
  header.writeUInt16LE(16, 34)
  header.write('data', 36)
  header.writeUInt32LE(samples.byteLength, 40)
  return Buffer.concat([header, Buffer.from(samples.buffer)])
}

/** The saved audio: each file under the data folder's audio folder with the hash of its content. */
function audio() {
  const folder = join(DATA, 'audio')
  if (!existsSync(folder)) return ''
  return readdirSync(folder, { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => join(entry.parentPath, entry.name))
    .sort()
    .map((file) => `${file} ${createHash('sha256').update(readFileSync(file)).digest('hex')}`)
    .join('\n')
}

/** Backs up, changes and deletes meetings, restores, and checks that everything is as it was. */
async function restore(child, api, meeting) {
  step('Making a backup')
  const file = join(WORK, 'tone.wav')
  writeFileSync(file, tone())
  const recorded = await api('POST', '/meetings/import', { path: file, title: 'Meeting with audio' })
  await until('the meeting with audio to be processed', 120, async () =>
    ['done', 'failed'].includes((await api('GET', `/meetings/${recorded.id}`)).meeting.status))
  const savedAudio = audio()
  check(savedAudio.includes('.wav'), 'The imported audio was not saved')
  mkdirSync(BACKUPS, { recursive: true })
  await api('PUT', '/backup/schedule', { every_days: 0 })
  await api('PUT', '/backup/folder', { folder: BACKUPS })
  await api('POST', '/backup')
  await until('the backup', 120, async () => {
    const backup = await api('GET', '/backup')
    if (backup.last_failure) throw fatal(`The backup failed: ${backup.last_failure.error}`)
    return !backup.running && backup.last
  })

  step('Changing and deleting meetings')
  await api('PATCH', `/meetings/${meeting}`, { title: 'Changed after the backup' })
  await api('PUT', `/meetings/${meeting}/note`, { body_markdown: 'Changed after the backup' })
  await api('DELETE', `/meetings/${recorded.id}`)
  await api('POST', '/meetings', { title: 'Made after the backup' })
  await shows('Changed after the backup')
  check(audio() !== savedAudio, 'Deleting the meeting kept its audio')

  step('Restoring')
  const item = (await api('GET', '/restore')).items.find((i) => i.kind === 'full')
  check(item, 'The app does not list the backup')
  check(!item.problem, `The app cannot restore the backup: ${item.problem}`)
  await api('POST', '/restore', { id: item.id })
  await until('the restore to be ready', 120, async () => {
    const { running, last_failure } = await api('GET', '/restore')
    if (last_failure) throw fatal(`The restore failed: ${JSON.stringify(last_failure)}`)
    return running?.phase === 'ready'
  })
  // What the button in the restore dialog does.
  await inPage(`await window.__TAURI_INTERNALS__.invoke('restart_to_restore')`)
  const after = await connect(child)
  const titles = (await after('GET', '/meetings')).map((m) => m.title).sort()
  const wanted = [MEETING.title, 'Meeting with audio'].sort()
  check(JSON.stringify(titles) === JSON.stringify(wanted), `After the restore the meetings are ${JSON.stringify(titles)}`)
  check((await after('GET', `/meetings/${meeting}`)).note === NOTE, 'The restore did not bring the notes back')
  check(audio() === savedAudio, `The audio is not as it was:\n${savedAudio}\nand now:\n${audio()}`)
  check((await after('GET', '/restore')).last?.undo_id, 'The restore cannot be undone')
  await shows(MEETING.title)
}

function log() {
  const file = join(LOGS, 'meetingnotes.log')
  return existsSync(file) ? readFileSync(file, 'utf8') : ''
}

function keepLogs(name) {
  if (existsSync(LOGS)) cpSync(LOGS, join(WORK, `logs-${name}`), { recursive: true })
}

const fatal = (message) => Object.assign(new Error(message), { fatal: true })
let running = null
let scenario = 'before'

async function main() {
  const there = [DATA, ...APP_FOLDERS].filter((dir) => existsSync(dir))
  check(!installed() && there.length === 0, `AfterWords is already on this PC (${there.join(', ')}); this test deletes it`)
  for (const dir of [WORK, BACKUPS]) rmSync(dir, { recursive: true, force: true })
  mkdirSync(WORK, { recursive: true })
  // The app ignores the environment variable for this on purpose, so it takes a machine policy.
  powershell(`New-Item -Force '${DEBUG_KEY}' | Out-Null
    Set-ItemProperty '${DEBUG_KEY}' 'afterwords.exe' '--remote-debugging-port=${DEBUG_PORT}'`)

  scenario = 'new'
  step('A PC that never had AfterWords')
  let app = install(newSetup)
  check(app.version === newVersion, `Windows lists version ${app.version}, not ${newVersion}`)
  checkImports(app)
  let run = await start(app)
  await shows(FIRST_PAGE)
  await picture('new')
  await quit(app, run.child)
  keepLogs(scenario)
  await uninstall(app)
  for (const dir of [DATA, ...APP_FOLDERS]) rmSync(dir, { recursive: true, force: true, maxRetries: 20, retryDelay: 500 })

  scenario = 'older'
  step('A PC with an older version')
  app = install(oldSetup)
  check(app.version !== newVersion, `The older installer is also ${newVersion}`)
  const oldVersion = app.version
  run = await start(app)
  const { id } = await run.api('POST', '/meetings', MEETING)
  await run.api('PUT', `/meetings/${id}/note`, { body_markdown: NOTE })
  await quit(app, run.child)

  scenario = 'updated'
  app = install(newSetup)
  check(app.version === newVersion, `Windows lists version ${app.version}, not ${newVersion}`)
  check(!existsSync(join(app.dir, 'runtime.old')), 'The update left runtime.old behind')
  checkImports(app)
  run = await start(app)
  const kept = await run.api('GET', `/meetings/${id}`)
  check(kept.meeting.title === MEETING.title, `The meeting is now called "${kept.meeting.title}"`)
  check(kept.note === NOTE, 'The meeting lost its notes in the update')
  if (newVersion.includes('-')) {
    const copies = (await run.api('GET', '/restore')).items.filter((i) => i.kind === 'before_test')
    check(copies.length === 1 && !copies[0].problem, `The test version did not copy the meetings first: ${JSON.stringify(copies)}`)
  }
  await shows(MEETING.title)
  await picture('updated')
  scenario = 'restored'
  await restore(run.child, run.api, id)
  await picture('restored')
  await quit(app, run.child)
  keepLogs(scenario)
  await uninstall(app)
  step(`${newVersion} installs, starts, updates ${oldVersion} with its meetings, and restores a backup`)
}

try {
  await main()
} catch (e) {
  console.log(`::error::Installer test (${scenario}): ${e.message.replaceAll('\n', ' ')}`)
  if (existsSync(WORK)) {
    await picture(`${scenario}-failed`).catch(() => {})
    keepLogs(`${scenario}-failed`)
    console.log(`The end of the app's log:\n${log().split('\n').slice(-40).join('\n')}`)
  }
  running?.kill()
  process.exitCode = 1
}

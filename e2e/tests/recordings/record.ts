import { execFileSync } from 'node:child_process'
import { appendFileSync, existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { cpus } from 'node:os'
import { join } from 'node:path'
import { expect, test as base, type App } from '../../rig/app.ts'
import { judgeLive, judgePeople, judgeTimes, judgeTrack, type Said, type Shot, type Written } from '../../rig/judge.ts'
import { E2E, PYTHON } from '../../rig/paths.ts'
import { PulseSound, type Sound } from '../../rig/sound.ts'
import { WindowsSound } from '../../rig/windows-sound.ts'

/**
 * The speech model can crash on this processor, which some of GitHub's machines have. The app then starts it again
 * without the newest instructions, but the live text of that recording is lost (#172). So here it starts without them.
 */
const CAN_CRASH = cpus()[0]?.model.includes('8573C')

export const test = base.extend<{ sound: Sound }>({
  start: 'empty',
  sound: async ({}, use) => {
    const sound = process.platform === 'win32' ? new WindowsSound() : await PulseSound.start()
    await use(sound)
    await sound.stop()
  },
  env: async ({ sound }, use) => use({ ...sound.env, ...(CAN_CRASH && { MEETINGNOTES_PLAIN_CPU: '1' }) }),
})

type Track = ReturnType<typeof judgeTrack>

export interface Scene {
  mic: string
  system: string
  said: Said[]
  /** Its length in seconds. */
  length: number
}

export function mix(app: App, name: string): Scene {
  const folder = join(app.folder, name)
  mkdirSync(folder)
  execFileSync(PYTHON, [join(E2E, 'scenes', 'scene.py'), name, folder], { stdio: 'inherit' })
  const said = JSON.parse(readFileSync(join(folder, 'said.json'), 'utf8')) as Said[]
  return { mic: join(folder, 'mic.wav'), system: join(folder, 'system.wav'), said, length: said.at(-1)!.end + 0.7 }
}

interface Status {
  active: boolean
  meeting_id: number | null
  elapsed_ms: number
  mic_active: boolean
  system_active: boolean
  live_transcript: 'off' | 'starting' | 'on' | 'ended'
  /** False while the computer is too slow for the newest words. */
  live_keeps_up: boolean
}
const recording = (app: App) => app.api<Status>('GET', '/recording/status')

const recorder = (app: App) => app.page.getByRole('region', { name: /Recorder/ })

/** Presses the button as a person does, and gives the new meeting's id once it records. */
export async function startRecording(app: App) {
  await app.page.locator('#sidebar').getByRole('button', { name: 'New recording', exact: true }).click()
  let id: number | null = null
  await expect
    .poll(async () => {
      const status = await recording(app)
      id = status.meeting_id
      return status.active && status.mic_active && status.system_active
    }, { timeout: 20_000 })
    .toBe(true)
  return id!
}

export async function stopRecording(app: App) {
  await recorder(app).getByRole('button', { name: 'Stop' }).click()
}

export interface Meeting {
  meeting: { title: string; status: string; language: string | null }
  summary: { body_markdown: string } | null
  timings: { step: string; seconds: number }[]
}

/** Now and then one of GitHub's Windows machines needs five times as long as the others. */
export async function finished(app: App, id: number, minutes = 9) {
  const meeting = () => app.api<Meeting>('GET', `/meetings/${id}`)
  await expect.poll(async () => (await meeting()).meeting.status, { timeout: minutes * 60_000, intervals: [1000] }).toMatch(/done|failed/)
  const end = await meeting()
  expect(end.meeting.status).toBe('done')
  return end
}

export async function written(app: App, id: number): Promise<Written[]> {
  const { segments } = await app.api<{ segments: { start_ms: number; text: string; track: 'mic' | 'system'; speaker: string | null }[] }>('GET', `/meetings/${id}/transcript`)
  return segments.map((line) => ({ track: line.track, speaker: line.speaker ?? '', text: line.text, start: line.start_ms / 1000 }))
}

/**
 * Reads the transcript off the screen once a second for as long as the scene plays. `tooSlow` counts how often
 * the app said by then that the computer is too slow for the newest words.
 */
async function watch(app: App, started: number, seconds: number) {
  const shots: Shot[] = []
  let tooSlow = 0
  while (Date.now() - started < seconds * 1000) {
    const text = await app.page.locator('[data-segment]').allTextContents()
    shots.push({ at: (Date.now() - started) / 1000, text: text.join(' ') })
    if (!(await recording(app)).live_keeps_up) tooSlow += 1
    await app.page.waitForTimeout(1000)
  }
  return { shots, tooSlow }
}

/** Keeps numbers of this test in a file, for the table of all the parts before a release (packaging/release-check.mjs). */
export function keep(numbers: object) {
  const folder = join(E2E, 'out', 'numbers')
  const file = join(folder, `${test.info().title}.json`)
  mkdirSync(folder, { recursive: true })
  const before = existsSync(file) ? (JSON.parse(readFileSync(file, 'utf8')) as object) : {}
  writeFileSync(file, JSON.stringify({ ...before, ...numbers }))
}

/** Adds a row to the table on the page of the run on GitHub. */
function tabulate(result: { scene: string; language: { spoken: string; written: string | null }; mic: Track; system: Track; people: ReturnType<typeof judgePeople>; live: ReturnType<typeof judgeLive>; readyAfter: number; slow: boolean }) {
  const file = process.env.GITHUB_STEP_SUMMARY
  if (!file) return
  if (!existsSync(file) || statSync(file).size === 0) {
    const head = ['Meeting', 'Language', 'People', 'Microphone: lost, added', 'Computer: lost, added', 'Person with the most lost', 'Right name', 'Live text: microphone, computer', 'Its middle word behind, and 9 of 10 words: microphone, computer', 'Ready after Stop']
    appendFileSync(file, `| ${head.join(' | ')} |\n|${' --- |'.repeat(head.length)}\n`)
  }
  const percent = (share: number) => `${Math.round(share * 100)} %`
  const words = ({ lost, added }: Track) => `${percent(lost)}, ${percent(added)}`
  const { scene, language, mic, system, people, live, readyAfter, slow } = result
  const worst = Object.entries(people.lost).reduce((a, b) => (b[1] > a[1] ? b : a))
  const instead = (got: unknown, right: unknown) => (got === right ? String(got) : `**${String(got)}** and not ${String(right)}`)
  const seconds = ({ middle, most }: { middle?: number; most?: number }) => (middle === undefined ? (slow ? 'too slow' : 'nothing') : `${Math.round(middle)} s (${Math.round(most!)} s)`)
  appendFileSync(file, `| ${[scene, instead(language.written, language.spoken), instead(people.tags, Object.keys(people.own).length), words(mic), words(system), `${worst[0]}, ${percent(worst[1])}`, percent(people.right), `${percent(live.mic.shown)}, ${percent(live.system.shown)}`, `${seconds(live.mic)}, ${seconds(live.system)}`, `${Math.round(readyAfter)} s`].join(' | ')} |\n`)
}

/**
 * Records one scene from the first to the last word, with these settings, and judges what was written. The summary may
 * take this many minutes.
 */
export async function recordScene(app: App, sound: Sound, name: string, settings = {}, minutes?: number) {
  const scene = mix(app, name)
  await app.api('PATCH', '/settings', settings)
  const id = await startRecording(app)
  const panel = app.page.getByRole('button', { name: 'Transcript', exact: true })
  if ((await panel.getAttribute('aria-pressed')) === 'false') await panel.click()
  await expect(app.page.getByRole('heading', { name: 'Transcript' })).toBeVisible()
  const playing = await sound.play(scene.mic, scene.system)
  const ahead = (await recording(app)).elapsed_ms / 1000 - (Date.now() - playing.started) / 1000
  const { shots, tooSlow } = await watch(app, playing.started, scene.length)
  await playing.over
  await app.page.screenshot({ path: test.info().outputPath('end.png') })
  const { live_transcript: liveState } = await recording(app)
  await stopRecording(app)
  const stopped = Date.now()
  const { meeting, timings } = await finished(app, id, minutes)
  // How long the summary takes is up to the model that writes it.
  const summing = timings.find(({ step }) => step === 'summarize')?.seconds ?? 0
  const readyAfter = (Date.now() - stopped) / 1000 - summing
  const lines = await written(app, id)
  const result = {
    id,
    scene: test.info().title,
    language: { spoken: scene.said[0]!.language, written: meeting.language },
    mic: judgeTrack('mic', scene.said, lines),
    system: judgeTrack('system', scene.said, lines),
    people: judgePeople(scene.said, lines),
    wrongBy: judgeTimes(scene.said, lines, ahead),
    live: judgeLive(scene.said, shots),
    liveState,
    tooSlow,
    readyAfter,
    // Some of GitHub's machines need nearly as long as the meeting took. There the live text comes too late to be judged.
    slow: readyAfter > scene.length / 2,
    // Of more than 400 sides of a meeting under this, none broke LIVE. The first that did was done after 0.485.
    quick: readyAfter < scene.length * 0.4,
  }
  tabulate(result)
  const { language, mic, system, people } = result
  keep({ language, people: { heard: people.tags, there: Object.keys(people.own).length }, lost: { mic: mic.lost, system: system.lost } })
  console.log(JSON.stringify(result))
  for (const line of lines) console.log(`  ${line.start.toFixed(0).padStart(4)} s ${line.track.padEnd(6)} ${line.speaker}: ${line.text}`)
  return result
}

export { expect }

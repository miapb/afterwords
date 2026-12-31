import { execFileSync } from 'node:child_process'
import { appendFileSync, readFileSync } from 'node:fs'
import { cpus } from 'node:os'
import { join } from 'node:path'
import type { App } from '../../rig/app.ts'
import { hear, judgePeople, judgeTimes, judgeTrack, lost, matching, wordsOf, type Said } from '../../rig/judge.ts'
import { Memory, PARTS, type Use } from '../../rig/memory.ts'
import { E2E, PYTHON } from '../../rig/paths.ts'
import { SMALL_MODEL } from '../../rig/small-model.ts'
import { expect, finished, keep, startRecording, stopRecording, test, written } from '../recordings/record.ts'

/** `place`: which shop the line is about, where it is about one. */
type Line = Said & { place: string }

const LANGUAGE = process.env.HOUR_LANGUAGE ?? 'en'
/** A number of shops, for a short meeting to try the test itself. */
const SHOPS = process.env.HOUR_SHOPS
const MODEL = process.env.SUMMARY_MODEL
const OLLAMA = { default_engine: 'ollama', ollama_url: 'http://127.0.0.1:11434', ollama_model: MODEL }
/** The meeting is looked at in parts of ten minutes, so that a fault that grows shows. */
const PART_S = 600
/** What has to hold in every part, so far from what the app does that only a fault or a much worse version breaks it. */
const LIMITS = {
  /** How much of what was said may be missing, and how many lines have to carry the name of the one who said them. */
  lost: 0.15,
  names: 0.9,
  /** In the whole hour: how much is written that nobody said, how many lines are missing or there twice, and by how many seconds they stand wrong. */
  added: 0.12,
  lines: 3,
  // The worst of about 450 lines: 1.2 to 3.6 were measured. A clock that runs one percent wrong gives 36.
  wrongBy: 8,
  /** How much of one person's words may be missing. */
  person: 0.2,
  /**
   * The most seconds between a word and its place on the screen, for most of the time, and without a new line. In the
   * break nobody talks for two minutes.
   */
  behind: 60,
  still: 240,
  /** The most milliseconds until the page draws itself again, and to open the transcript afterwards. */
  frame: 500,
  opens: 3000,
  /**
   * The most memory in MB, also after Stop, and how much more the last part may use than the second. Without a graphics
   * chip OpenVINO keeps memory for each new length of text, about 3 GB in this hour, most of which it never touches.
   */
  memory: { service: 300, worker: 8000, window: 1200 },
  grows: { service: 100, worker: 4000, window: 500 },
  /**
   * The most seconds after Stop, without the summary: how long that takes is up to the model that writes it. A slow
   * computer has no live text and writes the whole hour then. And how many of them to tell the voices apart.
   */
  ready: 1200,
  readyWhenSlow: 5400,
  label: 300,
  labelWhenSlow: 600,
  /** How many of the shops in each third of the meeting the summary has to name. */
  shops: 0.5,
}
/**
 * GitHub's older processor writes ten times slower than the others, too slow for live text. The name tells it, and not
 * how long the app took, so that an app that got slower is red.
 */
const PROCESSOR = cpus()[0]?.model ?? ''
const SLOW = PROCESSOR.includes('EPYC 7763')
const LOOK_S = 15
/** How far back the end of the text on the screen is looked for in what was said. */
const BACK_S = 300

interface Look {
  /** Seconds after the first word. */
  at: number
  /** How many seconds ago the last word on the screen was said. */
  behind: number | undefined
  /** How many lines the page has, and how long it took to draw the next picture of itself, in milliseconds. */
  lines: number
  frame: number
  state: string
}

/** How long ago the last words on the screen were said. Two words of the same line in a row, as one can be there by chance. */
function behind(said: Said[], text: string, at: number) {
  const spoken = said
    .filter((line) => line.start <= at && line.end > at - BACK_S)
    .flatMap((line) => {
      const words = wordsOf(line.text)
      return words.map((word, i) => ({ word, end: line.start + ((line.end - line.start) * (i + 1)) / words.length }))
    })
    .filter(({ end }) => end <= at)
  const pairs = matching(spoken.map(({ word }) => word), wordsOf(text))
  const last = pairs.findLast(([a, b], i) => pairs[i - 1]?.[0] === a - 1 && pairs[i - 1]?.[1] === b - 1)
  return last && at - spoken[last[0]]!.end
}

/** A page that hangs answers never, and the job would end without a report. */
function answered<T>(asked: Promise<T>): Promise<T> {
  return Promise.race([asked, new Promise<never>((_, reject) => setTimeout(() => reject(new Error('The page did not answer for a minute')), 60_000).unref())])
}

async function look(app: App, said: Said[], started: number): Promise<Look> {
  const seen = app.page.evaluate(async () => {
    const asked = performance.now()
    await new Promise((drawn) => requestAnimationFrame(() => requestAnimationFrame(drawn)))
    const all = [...document.querySelectorAll('[data-segment]')]
    return { frame: performance.now() - asked, lines: all.length, text: all.slice(-60).map((line) => line.textContent).join(' ') }
  })
  const { lines, text, frame } = await answered(seen)
  const at = (Date.now() - started) / 1000
  const { live_transcript } = await app.api<{ live_transcript: string }>('GET', '/recording/status')
  return { at, behind: behind(said, text, at), lines, frame, state: live_transcript }
}

/** The most seconds for which the page had no new line. The words of a shop come again in the next, so `behind` alone does not show it. */
function longestStill(looks: Look[]) {
  let since = looks[0]!
  return most(
    looks.map((one) => {
      if (one.lines !== since.lines) since = one
      return one.at - since.at
    }),
  )
}

const middle = (numbers: number[]) => numbers.toSorted((a, b) => a - b)[Math.floor(numbers.length / 2)]
const most = (numbers: number[]) => Math.max(...numbers)
const percent = (part: number) => `${Math.round(part * 100)} %`

function table(head: string[], rows: (string | number | undefined)[][]) {
  const text = `\n| ${head.join(' | ')} |\n|${' --- |'.repeat(head.length)}\n${rows.map((row) => `| ${row.map((cell) => cell ?? '-').join(' | ')} |\n`).join('')}`
  console.log(text)
  if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, text)
}

test('an hour', async ({ app, sound }) => {
  test.setTimeout((MODEL ? 5.4 : 2.8) * 3600_000)
  console.log(PROCESSOR)
  const folder = join(app.folder, 'hour')
  execFileSync(PYTHON, [join(E2E, 'scenes', 'hour.py'), LANGUAGE, folder, ...(SHOPS ? ['--shops', SHOPS] : [])], { stdio: 'inherit' })
  const said = JSON.parse(readFileSync(join(folder, 'said.json'), 'utf8')) as Line[]
  const length = said.at(-1)!.end + 1
  await app.api('PATCH', '/settings', { ...(MODEL ? OLLAMA : {}), ...(process.env.HOUR_SMALL_MODEL ? SMALL_MODEL : {}) })
  const memory = new Memory()
  try {
    const id = await startRecording(app)
    const panel = app.page.getByRole('button', { name: 'Transcript', exact: true })
    if ((await panel.getAttribute('aria-pressed')) === 'false') await panel.click()
    await expect(app.page.getByRole('heading', { name: 'Transcript' })).toBeVisible()
    const playing = await sound.play(join(folder, 'mic.flac'), join(folder, 'system.flac'))
    const { elapsed_ms } = await app.api<{ elapsed_ms: number }>('GET', '/recording/status')
    const ahead = elapsed_ms / 1000 - (Date.now() - playing.started) / 1000
    const looks: Look[] = []
    while (Date.now() - playing.started < length * 1000) {
      looks.push(await look(app, said, playing.started))
      const { at, behind: late, lines, frame, state } = looks.at(-1)!
      console.log(`${Math.round(at)} s: ${lines} lines, ${late === undefined ? 'nothing new' : `${Math.round(late)} s behind`}, drawn in ${Math.round(frame)} ms, ${state} ${JSON.stringify(memory.used.at(-1))}`)
      await app.page.waitForTimeout(LOOK_S * 1000)
    }
    await playing.over
    await stopRecording(app)
    const stopped = Date.now()
    const { meeting, summary, timings } = await finished(app, id, MODEL ? 4 * 60 : 95)
    const ready = (Date.now() - stopped) / 1000
    console.log(JSON.stringify({ ready, timings }))

    const lines = await written(app, id)
    for (const line of lines) console.log(`  ${line.start.toFixed(0).padStart(4)} s ${line.track.padEnd(6)} ${line.speaker}: ${line.text}`)
    const tracks = { mic: judgeTrack('mic', said, lines), system: judgeTrack('system', said, lines) }
    const people = judgePeople(said, lines)
    const wrongBy = judgeTimes(said, lines, ahead)
    console.log(JSON.stringify({ language: meeting.language, tracks, people, wrongBy, ahead }))

    const heard = hear(said, lines)
    const count = Math.max(1, Math.round(length / PART_S))
    const parts = Array.from({ length: count }, (_, i) => {
      const within = (at: number) => at >= i * PART_S && at < (i === count - 1 ? length : (i + 1) * PART_S)
      const own = heard.filter((line) => within(line.start))
      const there = own.filter((line) => line.written > 0)
      const seen = looks.filter((one) => within(one.at))
      const used = memory.used.filter((use) => within((use.at - playing.started) / 1000))
      return {
        minutes: `${i * 10} to ${(i + 1) * 10}`,
        lost: lost(own),
        names: there.filter((line) => line.tag !== undefined && line.tag === people.own[line.person]).length / there.length,
        behind: middle(seen.map((one) => one.behind ?? BACK_S)),
        lines: seen.at(-1)?.lines,
        frame: most(seen.map((one) => one.frame)),
        ...Object.fromEntries(PARTS.map((part) => [part, middle(used.map((use) => use[part]))])),
      } as { minutes: string; lost: number; names: number; behind: number; lines: number; frame: number } & Omit<Use, 'at'>
    })
    const mb = (number: number | undefined) => (number === undefined ? '-' : `${Math.round(number)} MB`)
    table(
      ['Minutes', 'Words lost', 'Right name', 'Live text behind', 'Lines on the page', 'Slowest picture', ...PARTS],
      parts.map((part) => [part.minutes, percent(part.lost), percent(part.names), SLOW ? 'too slow' : `${Math.round(part.behind)} s`, part.lines, `${Math.round(part.frame)} ms`, ...PARTS.map((name) => mb(part[name]))]),
    )
    const after = memory.used.filter((use) => use.at > stopped)
    table(
      ['After Stop', 'Took', ...PARTS.map((part) => `Most memory: ${part}`)],
      [['all', `${Math.round(ready)} s`, ...PARTS.map((part) => mb(most(after.map((use) => use[part]))))], ...timings.map(({ step, seconds }) => [step, `${Math.round(seconds)} s`])],
    )

    const text = summary?.body_markdown ?? ''
    console.log(`${meeting.title}\n\n${text}`)
    const opened = Date.now()
    await app.go('/')
    await app.go(`/meetings/${id}`)
    await app.page.getByRole('button', { name: 'Transcript', exact: true }).first().click()
    await expect(app.page.locator('[data-segment]').last()).toBeVisible({ timeout: 60_000 })
    const opens = Date.now() - opened
    console.log(`The transcript opened in ${opens} ms`)

    const seconds = (step: string) => timings.find((one) => one.step === step)?.seconds ?? 0
    const hours = Math.max(1, length / 3600)
    const still = longestStill(looks)
    const pause = said.slice(1).flatMap((line, i) => (line.start - said[i]!.end > 60 ? { from: said[i]!.end + 5, to: line.start - 5 } : []))
    const inTheBreak = lines.filter(({ start }) => pause.some(({ from, to }) => start - ahead > from && start - ahead < to))
    const whyEnded = app.log.match(/live transcript ended \((.*?)\)/)?.[1]
    console.log(JSON.stringify({ still, whyEnded }))
    keep({ parts, ready, timings, people, slow: SLOW, still, whyEnded, opens, lost: { mic: tracks.mic.lost, system: tracks.system.lost } })
    expect.soft(meeting.language, 'the language of the meeting').toBe(said[0]!.language)
    expect.soft(people.tags, 'how many people the transcript names').toBe(Object.keys(people.own).length)
    expect.soft(people.own.me, 'the name of the person at the microphone').toBe('me')
    for (const [person, share] of Object.entries(people.lost)) expect.soft(share, `lost of ${person}`).toBeLessThan(LIMITS.person)
    for (const [track, { added, missing, twice }] of Object.entries(tracks)) {
      expect.soft(added, `added on ${track}`).toBeLessThan(LIMITS.added)
      expect.soft(missing.length > LIMITS.lines ? missing : [], `lines missing on ${track}`).toEqual([])
      expect.soft(twice.length > LIMITS.lines ? twice : [], `lines written twice on ${track}`).toEqual([])
    }
    expect.soft(inTheBreak.map((line) => line.text), 'written in the break, when nobody talks').toEqual([])
    expect.soft(wrongBy, 'seconds that a line stands wrong').toBeLessThan(LIMITS.wrongBy)
    for (const part of parts) {
      expect.soft(part.lost, `lost in minutes ${part.minutes}`).toBeLessThan(LIMITS.lost)
      expect.soft(part.names, `right names in minutes ${part.minutes}`).toBeGreaterThan(LIMITS.names)
      expect.soft(part.frame, `milliseconds to draw the page in minutes ${part.minutes}`).toBeLessThan(LIMITS.frame)
      if (!SLOW) expect.soft(part.behind, `seconds the live text was behind in minutes ${part.minutes}`).toBeLessThan(LIMITS.behind)
    }
    if (SLOW) {
      // The app needs some minutes to find out, and a small model can be quick enough.
      if (!SHOPS && !process.env.HOUR_SMALL_MODEL) expect.soft(whyEnded, 'why the live text ended on a slow computer').toBe('this PC does not keep up')
    } else {
      expect.soft(looks.at(-1)!.state, 'the live text at the end').toBe('on')
      expect.soft(still, 'seconds without a new line').toBeLessThan(LIMITS.still)
    }
    for (const part of PARTS) {
      // None at all when no process was found, or when it had ended.
      expect.soft(Math.min(...parts.map((one) => one[part])), `the memory of the ${part}`).toBeGreaterThan(20)
      expect.soft(most(memory.used.map((use) => use[part])), `the most memory of the ${part}`).toBeLessThan(LIMITS.memory[part])
      expect.soft(parts.at(-1)![part] - parts[Math.min(1, parts.length - 1)]![part], `how much more memory the ${part} used in the end`).toBeLessThan(LIMITS.grows[part])
    }
    expect.soft(ready - seconds('summarize'), 'seconds after Stop until the transcript was ready').toBeLessThan((SLOW ? LIMITS.readyWhenSlow : LIMITS.ready) * hours)
    expect.soft(seconds('label'), 'seconds to tell the voices apart').toBeLessThan((SLOW ? LIMITS.labelWhenSlow : LIMITS.label) * hours)
    expect.soft(opens, 'milliseconds until the transcript opened').toBeLessThan(LIMITS.opens)
    // A model has to say something about the start, the middle and the end. The stand-in shows what it was given.
    const told = MODEL ? text : app.summaries.asked.map(({ messages }) => messages.at(-1)!.content).join('\n')
    const places = [...new Set(said.map((line) => line.place).filter(Boolean))]
    for (const [n, third] of ['first', 'second', 'last'].entries()) {
      const there = places.slice(Math.floor((n * places.length) / 3), Math.max(1, Math.floor(((n + 1) * places.length) / 3)))
      // From the start of a word: "Assen" is in the Dutch word for washing.
      const named = there.filter((place) => new RegExp(`(?<!\\p{L})${place}`, 'iu').test(told))
      console.log(`Of the ${third} third of the shops, ${named.length} of ${there.length} are in the summary`)
      expect.soft(named.length / there.length, `shops of the ${third} third in the summary`).toBeGreaterThanOrEqual(LIMITS.shops)
    }
  } finally {
    memory.stop()
  }
})

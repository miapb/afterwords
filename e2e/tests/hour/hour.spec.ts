import { appendFileSync, existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { App } from '../../rig/app.ts'
import { hear, judgePeople, judgeTimes, judgeTrack, lost, matching, wordsOf, type Said } from '../../rig/judge.ts'
import { Memory, PARTS, type Use } from '../../rig/memory.ts'
import { OUT } from '../../rig/paths.ts'
import { SMALL_MODEL } from '../../rig/small-model.ts'
import { expect, finished, keep, startRecording, stopRecording, test, written } from '../recordings/record.ts'

type Line = Said & { shop: number }

const FOLDER = process.env.HOUR ?? join(OUT, 'hour')
const MODEL = process.env.SUMMARY_MODEL
const OLLAMA = { default_engine: 'ollama', ollama_url: 'http://127.0.0.1:11434', ollama_model: MODEL }
/** The meeting is looked at in parts of ten minutes, so that a fault that grows shows. */
const PART_S = 600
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
  keepsUp: boolean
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

async function look(app: App, said: Said[], started: number): Promise<Look> {
  const { lines, text, frame } = await app.page.evaluate(async () => {
    const asked = performance.now()
    await new Promise((drawn) => requestAnimationFrame(() => requestAnimationFrame(drawn)))
    const all = [...document.querySelectorAll('[data-segment]')]
    return { frame: performance.now() - asked, lines: all.length, text: all.slice(-60).map((line) => line.textContent).join(' ') }
  })
  const at = (Date.now() - started) / 1000
  const status = await app.api<{ live_transcript: string; live_keeps_up: boolean }>('GET', '/recording/status')
  return { at, behind: behind(said, text, at), lines, frame, state: status.live_transcript, keepsUp: status.live_keeps_up }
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
  test.setTimeout(5.5 * 3600_000)
  if (!existsSync(join(FOLDER, 'said.json'))) throw new Error('First speak the meeting: e2e/scenes/hour.py')
  const said = JSON.parse(readFileSync(join(FOLDER, 'said.json'), 'utf8')) as Line[]
  const length = said.at(-1)!.end + 1
  await app.api('PATCH', '/settings', { ...(MODEL ? OLLAMA : {}), ...(process.env.HOUR_SMALL ? SMALL_MODEL : {}) })
  const memory = new Memory()
  try {
    const id = await startRecording(app)
    const panel = app.page.getByRole('button', { name: 'Transcript', exact: true })
    if ((await panel.getAttribute('aria-pressed')) === 'false') await panel.click()
    await expect(app.page.getByRole('heading', { name: 'Transcript' })).toBeVisible()
    const playing = await sound.play(join(FOLDER, 'mic.flac'), join(FOLDER, 'system.flac'))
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
    const { meeting, summary, timings } = await finished(app, id, 4 * 60)
    const ready = (Date.now() - stopped) / 1000
    console.log(JSON.stringify({ ready, timings }))

    const lines = await written(app, id)
    for (const line of lines) console.log(`  ${line.start.toFixed(0).padStart(4)} s ${line.track.padEnd(6)} ${line.speaker}: ${line.text}`)
    const tracks = { mic: judgeTrack('mic', said, lines), system: judgeTrack('system', said, lines) }
    const people = judgePeople(said, lines)
    const wrongBy = judgeTimes(said, lines, ahead)
    console.log(JSON.stringify({ language: meeting.language, tracks, people, wrongBy, ahead }))

    const heard = hear(said, lines)
    const parts = Array.from({ length: Math.ceil(length / PART_S) }, (_, i) => {
      const within = (at: number) => at >= i * PART_S && at < (i + 1) * PART_S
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
      parts.map((part) => [part.minutes, percent(part.lost), percent(part.names), `${Math.round(part.behind)} s`, part.lines, `${Math.round(part.frame)} ms`, ...PARTS.map((name) => mb(part[name]))]),
    )
    const after = memory.used.filter((use) => use.at > stopped)
    table(
      ['After Stop', 'Took', ...PARTS.map((part) => `Most memory: ${part}`)],
      [['all', `${Math.round(ready)} s`, ...PARTS.map((part) => mb(most(after.map((use) => use[part]))))], ...timings.map(({ step, seconds }) => [step, `${Math.round(seconds)} s`])],
    )

    const asked = app.summaries.asked.map(({ messages }) => messages.at(-1)!.content)
    console.log(JSON.stringify(asked.map((text) => text.length)))
    console.log(`${meeting.title}\n\n${summary?.body_markdown}`)
    keep({ parts, ready, timings, people, lost: { mic: tracks.mic.lost, system: tracks.system.lost } })

    const opened = Date.now()
    await app.go('/')
    await app.go(`/meetings/${id}`)
    await app.page.getByRole('button', { name: 'Transcript', exact: true }).first().click()
    await expect(app.page.locator('[data-segment]').last()).toBeVisible({ timeout: 60_000 })
    console.log(`The transcript opened in ${Date.now() - opened} ms`)
  } finally {
    memory.stop()
  }
})

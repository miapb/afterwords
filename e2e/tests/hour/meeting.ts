import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { App } from '../../rig/app.ts'
import type { Said } from '../../rig/judge.ts'
import { E2E, PYTHON } from '../../rig/paths.ts'
import { expect } from '../recordings/record.ts'

/** `place`: which shop the line is about, where it is about one. */
export type Line = Said & { place: string }

const LANGUAGE = process.env.HOUR_LANGUAGE ?? 'en'
/** A number of shops, for a short meeting to try the test itself. */
export const SHOPS = process.env.HOUR_SHOPS
/**
 * The summary has to speak of more than this share of the shops in each third of the meeting. With half of them, a
 * missing stretch that lies in two thirds would pass.
 */
const SPOKEN_OF = 0.5
/** So many words that were only said about one shop, in one sentence of the summary, speak of it. */
const OWN_WORDS = 2

/** Puts the hour together: its two sounds and what is said in them. */
export function hour(app: App) {
  const folder = join(app.folder, 'hour')
  execFileSync(PYTHON, [join(E2E, 'scenes', 'hour.py'), LANGUAGE, folder, ...(SHOPS ? ['--shops', SHOPS] : [])], { stdio: 'inherit' })
  const said = JSON.parse(readFileSync(join(folder, 'said.json'), 'utf8')) as Line[]
  return { folder, said }
}

/** The longer words, without most of their endings. */
function words(text: string) {
  return new Set(text.toLowerCase().match(/\p{L}{4,}/gu)?.map((word) => word.slice(0, 6)))
}

const wordsOf = (lines: Line[]) => words(lines.map((line) => line.text).join(' '))

/**
 * A summary has to say something about the start, the middle and the end. Small models sometimes leave out which shop it
 * is about ("the boiler gets cleaned twice a year"), so a shop also counts by what was only said about it.
 */
export function judgeShops(said: Line[], told: string) {
  const places = [...new Set(said.map((line) => line.place).filter(Boolean))]
  const sentences = told.split(/\n|(?<=[.!?;]) /).map(words)
  // From the start of a word: "Assen" is in the Dutch word for washing.
  const isNamed = (place: string) => new RegExp(`(?<!\\p{L})${place}`, 'iu').test(told)
  const isSpokenOf = (place: string) => {
    const others = wordsOf(said.filter((line) => line.place !== place))
    const own = [...wordsOf(said.filter((line) => line.place === place))].filter((word) => !others.has(word))
    return sentences.some((sentence) => own.filter((word) => sentence.has(word)).length >= OWN_WORDS)
  }
  return ['first', 'second', 'last'].map((third, n) => {
    const there = places.slice(Math.floor((n * places.length) / 3), Math.max(1, Math.floor(((n + 1) * places.length) / 3)))
    const named = there.filter(isNamed)
    const missing = there.filter((place) => !named.includes(place) && !isSpokenOf(place))
    const spokenOf = there.length - missing.length
    console.log(
      `Of the ${third} third of the shops, ${spokenOf} of ${there.length} are in the summary, ${named.length} by name. Missing: ${missing.join(', ') || 'none'}`,
    )
    expect.soft(spokenOf / there.length, `shops of the ${third} third in the summary`).toBeGreaterThan(SPOKEN_OF)
    return `${spokenOf} of ${there.length}, ${named.length} by name`
  })
}

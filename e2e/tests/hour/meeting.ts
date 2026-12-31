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
/** How many of the shops in each third of the meeting the summary has to name. */
const NAMED = 0.5

/** Puts the hour together: its two sounds and what is said in them. */
export function hour(app: App) {
  const folder = join(app.folder, 'hour')
  execFileSync(PYTHON, [join(E2E, 'scenes', 'hour.py'), LANGUAGE, folder, ...(SHOPS ? ['--shops', SHOPS] : [])], { stdio: 'inherit' })
  const said = JSON.parse(readFileSync(join(folder, 'said.json'), 'utf8')) as Line[]
  return { folder, said }
}

/** A summary has to say something about the start, the middle and the end. */
export function judgeShops(said: Line[], told: string) {
  const places = [...new Set(said.map((line) => line.place).filter(Boolean))]
  return ['first', 'second', 'last'].map((third, n) => {
    const there = places.slice(Math.floor((n * places.length) / 3), Math.max(1, Math.floor(((n + 1) * places.length) / 3)))
    // From the start of a word: "Assen" is in the Dutch word for washing.
    const missing = there.filter((place) => !new RegExp(`(?<!\\p{L})${place}`, 'iu').test(told))
    const named = there.length - missing.length
    console.log(`Of the ${third} third of the shops, ${named} of ${there.length} are in the summary. Missing: ${missing.join(', ') || 'none'}`)
    expect.soft(named / there.length, `shops of the ${third} third in the summary`).toBeGreaterThanOrEqual(NAMED)
    return `${named} of ${there.length}`
  })
}

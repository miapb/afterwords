import type { Track } from '../../rig/judge.ts'
import { expect, type recordScene } from './record.ts'

export interface Limits {
  /** How much of what was said may be missing, or be written where nobody said it. */
  words: number
  /** How much of one person's own words may be missing. Where it does not say, PERSON. */
  person: Record<string, number>
  /** How many lines may be missing. */
  missing: number
  /** How many lines may stand there twice. */
  twice: number
  /** How many of the lines that were written, if only in part, have to carry the name of the one who said them. */
  people: number
}
/** The app does up to 4 % each, and now and then gives one line the wrong name. */
const USUAL: Limits = { words: 0.12, person: {}, missing: 0, twice: 0, people: 0.9 }
const PERSON = 0.2
/** The most seconds that a line may stand before or after its time. */
const TIME_S = 4
/**
 * Text while recording: the least share of what was said on a track, and the most seconds until the middle word of it
 * stood there. With the app's own speech model GitHub's computers are too slow for the newest words, so half a minute
 * is normal.
 */
const LIVE = { shown: 0.3, behind: 45 }
/** The same on a computer that is only just fast enough, where as little as a quarter is shown, 54 seconds behind. */
const LIVE_LATE = { shown: 0.1, behind: 60 }

export const BOTH: Track[] = ['mic', 'system']

export function inTime(track: Track, live: { shown: number; middle?: number }, limit: { shown: number; behind: number }) {
  expect.soft(live.shown, `live text on ${track}`).toBeGreaterThan(limit.shown)
  expect.soft(live.middle, `seconds until the middle word on ${track} stood there`).toBeLessThan(limit.behind)
}

/** What has to be right in every recording. `tracks` are those that have text while the meeting still goes on. */
export function expectWritten({ language, people, live, liveState, quick, slow, wrongBy, ...heard }: Awaited<ReturnType<typeof recordScene>>, tracks: Track[], other: Partial<Limits> = {}) {
  const limits = { ...USUAL, ...other }
  expect.soft(language.written, 'the language of the meeting').toBe(language.spoken)
  expect.soft(people.tags, 'how many people the transcript names').toBe(Object.keys(people.own).length)
  for (const track of BOTH) {
    const { lost, added, missing, twice, joined } = heard[track]
    expect.soft(lost, `lost on ${track}`).toBeLessThan(limits.words)
    expect.soft(missing.length > limits.missing ? missing : [], `lines missing on ${track}`).toEqual([])
    expect.soft(added, `added on ${track}`).toBeLessThan(limits.words)
    expect.soft(twice.length > limits.twice ? twice : [], `lines written twice on ${track}`).toEqual([])
    expect.soft(joined, `lines that go on after a long pause on ${track}`).toEqual([])
  }
  for (const [person, lost] of Object.entries(people.lost)) expect.soft(lost, `lost of ${person}`).toBeLessThan(limits.person[person] ?? PERSON)
  const nameless = Object.entries(people.own).filter(([, tag]) => tag === undefined)
  expect.soft(nameless.map(([person]) => person), 'people without a name of their own').toEqual([])
  expect.soft(people.wrongFirst, 'people whose first line does not have their name').toEqual([])
  expect.soft(people.right, 'lines with the right name').toBeGreaterThan(limits.people)
  expect.soft(people.own.me, 'the name of the person at the microphone').toBe('me')
  expect.soft(wrongBy, 'seconds that a line stands wrong').toBeLessThan(TIME_S)
  // The app only gives up on live text in meetings this short when something breaks.
  expect.soft(['starting', 'on'], 'live text').toContain(liveState)
  if (slow) return
  for (const track of tracks) inTime(track, live[track], quick ? LIVE : LIVE_LATE)
}

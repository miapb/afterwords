import type { Track } from '../../rig/judge.ts'
import { SMALL_MODEL } from '../../rig/small-model.ts'
import { expect, recordScene, test } from './record.ts'

interface Limits {
  /** How much of what was said may be missing, or be written where nobody said it. */
  words: number
  /** How much of one person's own words may be missing. Where it does not say, PERSON. */
  person: Record<string, number>
  /** How many lines may be missing. */
  missing: number
  /** How many of the lines have to carry the name of the one who said them. */
  people: number
}
/** The app does up to 4 % each, and gets nearly all of the names. */
const USUAL: Limits = { words: 0.12, person: {}, missing: 0, people: 0.85 }
const PERSON = 0.2
/** Where the app does worse, and still has to write what it can and keep the people apart. */
const LIMITS: Record<string, Partial<Limits>> = {
  // The meeting that is about the names: not one of its ten lines without its own.
  'one-after-the-other': { people: 0.95 },
  // 12 % of the words are lost, and up to 18 % of what Kari says, who is far away.
  'one-room-far': { words: 0.2, person: { kari: 0.3 }, missing: 1 },
  // About 42 % are lost and 30 % added. Kari loses up to 74 %, the other person 16 %, and one or two of the sixteen
  // lines have no name or a wrong one.
  'one-room-far-cleaned': { words: 0.55, person: { me: 0.3, kari: 0.85 }, missing: 8, people: 0.7 },
}
/** The most seconds that a line may stand before or after its time. */
const TIME_S = 4
/**
 * Text while recording: the least share of what was said on a track, and the most seconds until the middle word of it
 * stood there. With the app's own speech model GitHub's computers are too slow for the newest words, so half a minute
 * is normal.
 */
const LIVE = { shown: 0.3, behind: 45 }
/** The same with the small model: 1 to 4 seconds, by how slow the computer is. Without the newest words it is over 9. */
const NEWEST = { shown: 0.7, behind: 7 }

function inTime(track: Track, live: { shown: number; middle?: number }, limit: { shown: number; behind: number }) {
  expect.soft(live.shown, `live text on ${track}`).toBeGreaterThan(limit.shown)
  expect.soft(live.middle, `seconds until the middle word on ${track} stood there`).toBeLessThan(limit.behind)
}

const BOTH: Track[] = ['mic', 'system']
/** Each scene, with the tracks that have text while the meeting still goes on, unless the computer is too slow for it. */
const SCENES: Record<string, Track[]> = {
  call: BOTH,
  // The app waits two minutes before it decides how much louder a quiet microphone has to be.
  'quiet-microphone': ['system'],
  'one-room': BOTH,
  // Nobody is on the call in these two. The second loses too much for a limit here.
  'one-room-far': ['mic'],
  'one-room-far-cleaned': [],
  // Half a minute of speech is over before the first text comes.
  norwegian: [],
  // The microphone hears the others too in these three.
  'mostly-listening': ['system'],
  loudspeakers: BOTH,
  'both-at-once': BOTH,
  'one-after-the-other': BOTH,
}

for (const [name, tracks] of Object.entries(SCENES))
  test(name, async ({ app, sound }) => {
    const limits = { ...USUAL, ...LIMITS[name] }
    const { people, live, liveState, slow, wrongBy, ...heard } = await recordScene(app, sound, name)
    for (const track of BOTH) {
      const { lost, added, missing, twice } = heard[track]
      expect.soft(lost, `lost on ${track}`).toBeLessThan(limits.words)
      expect.soft(missing.length > limits.missing ? missing : [], `lines missing on ${track}`).toEqual([])
      expect.soft(added, `added on ${track}`).toBeLessThan(limits.words)
      expect.soft(twice, `lines written twice on ${track}`).toEqual([])
    }
    for (const [person, lost] of Object.entries(people.lost)) expect.soft(lost, `lost of ${person}`).toBeLessThan(limits.person[person] ?? PERSON)
    expect.soft(people.right, 'lines with the right name').toBeGreaterThan(limits.people)
    expect.soft(people.own.me, 'the name of the person at the microphone').toBe('me')
    expect.soft(wrongBy, 'seconds that a line stands wrong').toBeLessThan(TIME_S)
    // The app only gives up on live text in meetings this short when something breaks.
    expect.soft(['starting', 'on'], 'live text').toContain(liveState)
    if (slow) return
    for (const track of tracks) inTime(track, live[track], LIVE)
  })

test('the newest words are shown within seconds', async ({ app, sound }) => {
  const { live, tooSlow } = await recordScene(app, sound, 'call', SMALL_MODEL)
  for (const track of BOTH) inTime(track, live[track], NEWEST)
  expect.soft(tooSlow, 'times that the app said that this computer is too slow').toBe(0)
})

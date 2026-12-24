import type { Track } from '../../rig/judge.ts'
import { expect, recordScene, test } from './record.ts'

/** How much of what was said may be missing, or be written where nobody said it. The app does up to 4 % each. */
const WORDS = 0.12
/** How many of the lines have to carry the name of the one who said them. The app gets nearly all. */
const PEOPLE = 0.85
/** In the meeting that is about this: not one of its ten lines without its name. */
const ALL_PEOPLE = 0.95
/** The most seconds that a line may stand before or after its time. */
const TIME_S = 4
/** Text while recording: the least share of what was said on a track, and the most that 9 of 10 words may be behind. */
const LIVE_SHOWN = 0.3
const LIVE_BEHIND_S = 60

const BOTH: Track[] = ['mic', 'system']
/** Each scene, with the tracks that have text while the meeting still goes on, unless the computer is too slow for it. */
const SCENES: Record<string, Track[]> = {
  call: BOTH,
  // The app waits two minutes before it decides how much louder a quiet microphone has to be.
  'quiet-microphone': ['system'],
  'one-room': BOTH,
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
    const { people, live, liveState, slow, wrongBy, ...heard } = await recordScene(app, sound, name)
    for (const track of BOTH) {
      const { lost, added, missing, twice } = heard[track]
      expect.soft(lost, `lost on ${track}`).toBeLessThan(WORDS)
      expect.soft(missing, `lines missing on ${track}`).toEqual([])
      expect.soft(added, `added on ${track}`).toBeLessThan(WORDS)
      expect.soft(twice, `lines written twice on ${track}`).toEqual([])
    }
    expect.soft(people.right, 'lines with the right name').toBeGreaterThan(name === 'one-after-the-other' ? ALL_PEOPLE : PEOPLE)
    expect.soft(people.own.me, 'the name of the person at the microphone').toBe('me')
    expect.soft(wrongBy, 'seconds that a line stands wrong').toBeLessThan(TIME_S)
    // The app only gives up on live text in meetings this short when something breaks.
    expect.soft(['starting', 'on'], 'live text').toContain(liveState)
    if (slow) return
    for (const track of tracks) expect.soft(live[track], `live text on ${track}`).toBeGreaterThan(LIVE_SHOWN)
    if (tracks.length) expect.soft(live.most, 'seconds until nine of ten of the live words stood there').toBeLessThan(LIVE_BEHIND_S)
  })

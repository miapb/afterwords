import type { Track } from '../../rig/judge.ts'
import { SMALL_MODEL } from '../../rig/small-model.ts'
import { BOTH, expectWritten, inTime, type Limits } from './limits.ts'
import { expect, recordScene, test } from './record.ts'

/** Where the app does worse, and still has to write what it can and keep the people apart. */
const LIMITS: Record<string, Partial<Limits>> = {
  // The meeting that is about the names: not one of its ten lines without its own.
  'one-after-the-other': { people: 0.95 },
  // 12 % of the words are lost, and up to 18 % of what Kari says, who is far away.
  'one-room-far': { words: 0.2, person: { kari: 0.3 }, missing: 1 },
  // About 42 % are lost and 30 % added. Kari loses up to 74 %, the other person 18 %. The speech model guesses the
  // unclear lines, and in 5 of 124 recordings a guess was something that had been said before.
  'one-room-far-cleaned': { words: 0.55, person: { me: 0.3, kari: 0.85 }, missing: 8, twice: 1 },
  // The person at the microphone says two of its ten lines, and each has to be theirs.
  'mostly-listening': { people: 0.95 },
}
/** The least live text with the small model, 1 to 4 seconds behind by how slow the computer is. Without the newest words it is over 9. */
const NEWEST = { shown: 0.7, behind: 7 }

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
  test(name, async ({ app, sound }) => expectWritten(await recordScene(app, sound, name), tracks, LIMITS[name]))

test('the newest words are shown within seconds', async ({ app, sound }) => {
  const { live, tooSlow } = await recordScene(app, sound, 'call', SMALL_MODEL)
  for (const track of BOTH) inTime(track, live[track], NEWEST)
  expect.soft(tooSlow, 'times that the app said that this computer is too slow').toBe(0)
})

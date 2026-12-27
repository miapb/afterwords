export type Track = 'mic' | 'system'

/** One line that was said in a scene; the times are seconds after the scene started. */
export interface Said {
  person: string
  track: Track
  /** As the app names it, such as "no". */
  language: string
  text: string
  start: number
  end: number
}

/** One line of the transcript. */
export interface Written {
  track: Track
  speaker: string
  text: string
  start: number
}

/** Lower case, without punctuation. */
export const wordsOf = (text: string) => text.toLowerCase().replace(/[^\p{L}\p{N}\s]/gu, ' ').split(/\s+/).filter(Boolean)

/** Which words of `a` are in `b`, in the same order: the pairs of the cheapest way to turn one into the other. */
export function matching(a: string[], b: string[]): [number, number][] {
  const cost = Array.from({ length: a.length + 1 }, (_, i) => new Uint16Array(b.length + 1).fill(i, 0, 1))
  for (let j = 0; j <= b.length; j++) cost[0]![j] = j
  for (let i = 1; i <= a.length; i++)
    for (let j = 1; j <= b.length; j++)
      cost[i]![j] = Math.min(cost[i - 1]![j]! + 1, cost[i]![j - 1]! + 1, cost[i - 1]![j - 1]! + (a[i - 1] === b[j - 1] ? 0 : 1))
  const pairs: [number, number][] = []
  for (let i = a.length, j = b.length; i > 0 && j > 0; ) {
    const here = cost[i]![j]!
    if (here === cost[i - 1]![j - 1]! + (a[i - 1] === b[j - 1] ? 0 : 1)) {
      if (a[i - 1] === b[j - 1]) pairs.push([i - 1, j - 1])
      i--
      j--
    } else if (here === cost[i - 1]![j]! + 1) i--
    else j--
  }
  return pairs.reverse()
}

const share = (part: number, whole: number) => (whole === 0 ? 0 : part / whole)

/** Every word of these lines and when it ends, as if each word took the same time. */
const spokenWords = (lines: Said[]) =>
  lines.flatMap((line, index) => {
    const words = wordsOf(line.text)
    const each = (line.end - line.start) / words.length
    return words.map((word, i) => ({ word, index, track: line.track, start: line.start + each * i, end: line.start + each * (i + 1) }))
  })

/** What became of one line that was said. */
export interface Heard extends Said {
  /** How many words it has, and how many of them were written on its track. */
  words: number
  written: number
  /** The name tag that most of these words got. */
  tag: string | undefined
}

const mostly = (counts: Map<string, number>) => [...counts].sort((x, y) => y[1] - x[1])[0]?.[0]

const count = (things: (string | undefined)[]) => {
  const counts = new Map<string, number>()
  for (const thing of things) if (thing !== undefined) counts.set(thing, (counts.get(thing) ?? 0) + 1)
  return counts
}

/** So many words of a line that was said are more than chance. */
const SOME_WORDS = 3
/**
 * After so many seconds without a word on its track, a new line has to begin: somebody else could have answered. The app
 * cuts at 2, but by the times that the speech model gives the words, and those can be half a second off.
 */
const PAUSE_S = 3

/** Finds the lines of one track in what was written there. All at once, so no word is counted for two lines. */
function find(track: Track, said: Said[], written: Written[]) {
  const lines = said.filter((line) => line.track === track)
  const spoken = spokenWords(lines)
  const rows = written.filter((line) => line.track === track)
  const got = rows.flatMap((row) => wordsOf(row.text).map((word, i, all) => ({ word, row, speaker: row.speaker, start: row.start, i, all: all.length })))
  const pairs = matching(spoken.map((w) => w.word), got.map((w) => w.word))
  const heard = lines.map((line, index): Heard => {
    const own = pairs.filter(([a]) => spoken[a]!.index === index)
    // Words without a name count too: a line where most have none has no tag.
    const tag = mostly(count(own.map(([, b]) => got[b]!.speaker ?? ''))) || undefined
    return { ...line, words: wordsOf(line.text).length, written: own.length, tag }
  })
  const used = new Set(pairs.map(([, b]) => b))
  // How much later than it was said each written line stands, when it begins with the right word and most of the rest
  // is right too: a line that belongs to the other track can share a word by chance.
  const later = pairs.flatMap(([a, b]) => {
    const { start, i, all } = got[b]!
    return i === 0 && pairs.filter(([, other]) => other >= b && other < b + all).length > all / 2 && spoken[a] ? [start - spoken[a].start] : []
  })
  const joined = rows.filter((row) => {
    const own = pairs.filter(([, b]) => got[b]!.row === row).map(([a]) => spoken[a]!.index)
    const parts = lines.flatMap((_, index) => (own.filter((other) => other === index).length >= SOME_WORDS ? [index] : []))
    // From its first part to its last, with the lines between them of which hardly a word is right.
    return lines.slice(parts[0], (parts.at(-1) ?? -1) + 1).some((line, i, all) => i > 0 && line.start - all[i - 1]!.end >= PAUSE_S)
  })
  return { heard, later, joined: joined.map((row) => row.text), over: got.filter((_, b) => !used.has(b)).map((w) => w.word) }
}

const sum = (numbers: number[]) => numbers.reduce((a, b) => a + b, 0)

/** The share of the words of these lines that is missing. */
export const lost = (lines: Heard[]) => 1 - share(sum(lines.map((line) => line.written)), sum(lines.map((line) => line.words)))

export const hear = (said: Said[], written: Written[]) => (['mic', 'system'] as const).flatMap((track) => find(track, said, written).heard)

/**
 * How much of what one track heard was written, and how much was written that nobody said there. A line is `missing`
 * when more than half of it was not written, and stands there `twice` when more than half of it is left over. A written
 * line is `joined` when it goes on after a long pause: what somebody else said in between then stands after all of it.
 */
export function judgeTrack(track: Track, said: Said[], written: Written[]) {
  const { heard, over, joined } = find(track, said, written)
  const words = sum(heard.map((line) => line.words))
  return {
    said: words,
    // On a track where nobody speaks, nothing can be lost and every word is one too many.
    lost: words === 0 ? 0 : lost(heard),
    added: share(over.length, words || over.length),
    missing: heard.filter((line) => line.written < line.words / 2).map((line) => line.text),
    twice: heard.filter((line) => matching(wordsOf(line.text), over).length > line.words / 2).map((line) => line.text),
    joined,
  }
}

/**
 * How many seconds the written line that is furthest from its place stands wrong. The recording had gone on for `ahead`
 * seconds when the scene started.
 */
export function judgeTimes(said: Said[], written: Written[], ahead: number) {
  const later = (['mic', 'system'] as const).flatMap((track) => find(track, said, written).later)
  return Math.max(0, ...later.map((seconds) => Math.abs(seconds - ahead)))
}

/**
 * Gives each person the name tag that most of their lines have, and each tag to one person only: the pair with the most
 * lines first. So when one person's lines are split evenly between a tag of their own and somebody else's, only the lines
 * with the wrong one are wrong. Whoever has no tag left has none.
 */
function tagsOf(lines: Heard[]) {
  const people = [...new Set(lines.map((line) => line.person))]
  const own = new Map<string, string | undefined>(people.map((person) => [person, undefined]))
  const taken = new Set<string>()
  const pairs = people.flatMap((person) => [...count(lines.filter((line) => line.person === person).map((line) => line.tag))].map(([tag, times]) => ({ person, tag, times })))
  for (const { person, tag } of pairs.sort((a, b) => b.times - a.times)) {
    if (own.get(person) !== undefined || taken.has(tag)) continue
    own.set(person, tag)
    taken.add(tag)
  }
  return own
}

/**
 * Whether each person has a name tag of their own, and the person at the microphone the tag "me". `right` is the share
 * of lines that have their person's own tag, of those of which anything was written. `wrongFirst` are the people whose
 * first line does not have it, unless that is lost: the voice model knows nobody at the start of a call. `lost` is the
 * share of each person's own words that is missing: a weak voice can go missing while most of the meeting is written.
 */
export function judgePeople(said: Said[], written: Written[]) {
  const heard = hear(said, written)
  const own = tagsOf(heard)
  // A line that is lost has no name to be wrong. `lost` tells of it.
  const there = heard.filter((line) => line.written > 0)
  const isRight = ({ tag, person }: Heard) => tag !== undefined && tag === own.get(person) && (tag === 'me') === (person === 'me')
  return {
    tags: new Set(written.map((line) => line.speaker).filter(Boolean)).size,
    right: share(there.filter(isRight).length, there.length),
    wrongFirst: [...own.keys()].filter((person) => {
      const first = heard.find((line) => line.person === person)!
      return there.includes(first) && !isRight(first)
    }),
    own: Object.fromEntries(own),
    lost: Object.fromEntries([...own.keys()].map((person) => [person, lost(heard.filter((line) => line.person === person))])),
  }
}

/** What stood on the screen, seconds after the scene started. */
export interface Shot {
  at: number
  text: string
}

/**
 * Of each track, the share of what was said that stood on the screen before the end, and how long after a word was said
 * it stood there, in seconds: for the middle word, and for nine out of ten.
 */
export function judgeLive(said: Said[], shots: Shot[]) {
  const spoken = spokenWords(said)
  const seen = new Map<number, number>()
  let before = ''
  for (const shot of shots) {
    if (shot.text === before) continue
    before = shot.text
    const soFar = spoken.filter((word) => word.end <= shot.at)
    for (const [index] of matching(soFar.map((w) => w.word), wordsOf(shot.text))) {
      if (!seen.has(index)) seen.set(index, shot.at - spoken[index]!.end)
    }
  }
  const judge = (track: Track) => {
    const behind = [...seen].filter(([index]) => spoken[index]!.track === track).map(([, seconds]) => seconds).sort((x, y) => x - y)
    return {
      shown: share(behind.length, spoken.filter((word) => word.track === track).length),
      middle: behind[Math.floor(behind.length / 2)],
      most: behind[Math.floor(behind.length * 0.9)],
    }
  }
  return { mic: judge('mic'), system: judge('system') }
}

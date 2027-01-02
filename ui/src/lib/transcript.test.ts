import { describe, expect, it } from 'vitest'
import type { StateSnapshot } from '../api/types'
import { liveNote, paragraphs, withNewest, type Line } from './transcript'

const line = (id: number, start: number, end: number, speaker: string | null, text = 'words here'): Line => ({
  id,
  start_ms: start,
  end_ms: end,
  speaker,
  text,
})

describe('paragraphs', () => {
  it('joins one person talking on, and starts anew at a pause or another speaker', () => {
    const result = paragraphs([
      line(1, 0, 1800, 'Me'),
      line(2, 1900, 3600, 'Me'),
      line(3, 3700, 5000, 'Others'),
      line(4, 5100, 6000, 'Me'),
      line(5, 8000, 9000, 'Me'),
    ])
    expect(result.map((p) => [p.speaker, p.start_ms, p.lines.map((l) => l.id)])).toEqual([
      ['Me', 0, [1, 2]],
      ['Others', 3700, [3]],
      ['Me', 5100, [4]],
      ['Me', 8000, [5]],
    ])
  })

  it('starts anew where a part is missing, also when the next line begins a little too early', () => {
    const lines = [line(1, 0, 1800, 'Me'), line(2, 1900, 3600, 'Me'), line(3, 3500, 5000, 'Me')]
    expect(paragraphs(lines, [3600]).map((p) => p.lines.map((l) => l.id))).toEqual([[1, 2], [3]])
    expect(paragraphs(lines, [0, 9000])).toHaveLength(1)
  })

  it('starts a new piece at the end of a sentence once one has gone on for 10 seconds', () => {
    const result = paragraphs([
      line(1, 0, 4000, 'Me', 'The oven comes on Thursday.'),
      line(2, 4000, 9900, 'Me', 'Then we need the flour,'),
      line(3, 10_000, 14_000, 'Me', '(enough for a week.)'),
      line(4, 14_100, 18_000, 'Me', 'I will order it today.'),
      line(5, 18_000, 23_900, 'Me', '»The shelves can wait.«'),
      line(6, 24_100, 27_000, 'Me', 'Nobody needs them yet.'),
    ])
    expect(result.map((p) => [p.start_ms, p.lines.map((l) => l.id)])).toEqual([
      [0, [1, 2, 3]],
      [14_100, [4, 5]],
      [24_100, [6]],
    ])
  })

  it('starts a new piece when one gets too long, also inside a sentence', () => {
    const long = 'x'.repeat(140)
    const result = paragraphs([line(1, 0, 1000, 'Me', long), line(2, 1000, 2000, 'Me', long), line(3, 2000, 3000, 'Me', long)])
    expect(result.map((p) => p.lines.length)).toEqual([2, 1])
  })

  it('leaves the pieces that are there as they are when more is said', () => {
    const lines = Array.from({ length: 40 }, (_, i) => line(i + 1, i * 3000, i * 3000 + 2900, 'Me', i % 3 ? 'and so on' : 'Said.'))
    const starts = (some: readonly Line[]) => paragraphs(some).map((p) => p.start_ms)
    const all = starts(lines)
    for (let said = 1; said < lines.length; said++) {
      const soFar = starts(lines.slice(0, said))
      expect(soFar).toEqual(all.slice(0, soFar.length))
    }
  })

  it('treats lines without a speaker as one speaker and joins overlapping lines', () => {
    const result = paragraphs([line(1, 0, 5000, null), line(2, 3000, 4000, null), line(3, 5500, 6000, null), line(4, 6100, 7000, 'Me')])
    expect(result.map((p) => p.lines.map((l) => l.id))).toEqual([[1, 2, 3], [4]])
  })

  it('gives nothing for no lines', () => {
    expect(paragraphs([])).toEqual([])
  })
})

describe('withNewest', () => {
  it('puts the newest words where they were said, marked, without ids of the transcript', () => {
    const lines = [line(1, 0, 1000, 'me'), line(2, 5000, 6000, 'me')]
    const said = { start_ms: 3000, end_ms: 4000, speaker: 'others', text: 'and then' }
    const result = withNewest(lines, [said, { ...said, start_ms: 7000 }])
    expect(result.map((l) => [l.id, l.start_ms, l.newest ?? false])).toEqual([
      [1, 0, false],
      [-1, 3000, true],
      [2, 5000, false],
      [-2, 7000, true],
    ])
  })
})

describe('liveNote', () => {
  it('explains the grey words wherever there are some', () => {
    const newest = [{ start_ms: 0, end_ms: 900, text: 'said', track: 'mic', speaker: 'me' }] as const
    const note = (keepsUp: boolean, words: readonly unknown[]) =>
      liveNote({ live_transcript: 'on', live_keeps_up: keepsUp, live_newest: words } as StateSnapshot['recording'], null)
    expect(note(true, newest)).toMatch(/^Live\. The grey words/)
    expect(note(false, newest)).toMatch(/half a minute behind\. Grey words can still change/)
    expect(note(false, [])).not.toMatch(/grey/i)
  })
})

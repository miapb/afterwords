import type { TranscriptLine, WhereSaid } from '../api/types'
import { isSelf } from './actionItems'

/** As many times as fit after a task; the first ones tell where to look. */
const MAX_PLACES = 3
/** Lines this close are one place: the transcript shows them together. */
const SAME_PLACE_MS = 60_000

/** One line for each place in the meeting where something was said. */
export function saidPlaces(said: WhereSaid | null | undefined): TranscriptLine[] {
  const places: TranscriptLine[] = []
  let last: number | null = null
  for (const line of said?.lines ?? []) {
    if (last == null || line.start_ms - last > SAME_PLACE_MS) places.push(line)
    last = line.start_ms
  }
  return places.slice(0, MAX_PLACES)
}

export interface Doubt {
  /** What to look at, such as "Check the person". */
  check: string
  why: string
}

/** What to check about a task or a decision. What the person has settled themselves is left out by the service. */
export function doubtsOf(about: 'task' | 'decision', said: WhereSaid | null | undefined): Doubt[] {
  return (said?.doubts ?? []).map(({ kind, what }) => {
    switch (kind) {
      case 'not_found':
        return { check: `Check the ${about}`, why: 'it was not found in the transcript.' }
      case 'owner':
        return {
          check: 'Check the person',
          why: isSelf(what ?? '') ? 'you neither speak nor are named there.' : `${what} neither speaks nor is named there.`,
        }
      case 'date':
        return { check: 'Check the date', why: `“${what}” was not said there.` }
      case 'amount':
        return { check: 'Check the number', why: `“${what}” was not said in the meeting.` }
    }
  })
}

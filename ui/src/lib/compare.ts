import type { CompareInfo, Comparison, Disagreement } from '../api/types'
import { withoutClass } from './status'

/** The service's limits for notes from others. */
export const MAX_AUTHOR_CHARS = 100
export const MAX_NOTE_CHARS = 100_000
export const MAX_OTHER_NOTES = 20

/** The service keeps "Me" for the owner's notes, so an added note must name someone else. */
export const isOwnName = (author: string) => /^(me|you|myself)$/i.test(author.trim())

/** The element id of an added note on the meeting page, for search hits that point at it. */
export const otherNoteId = (noteId: number) => `other-note-${noteId}`

/** The service's fixed reason when the draft was edited after a run started; retrying cannot help then. */
export const EDITED_SINCE_STARTED = 'The combined notes were edited after this run was started. Start a new comparison.'

/** The same for an update with choices: the draft it was to rewrite changed meanwhile. */
export const EDITED_SINCE_UPDATE_STARTED = 'The combined notes changed after this update was started. Update them again.'

/** An update whose answer rewrote more than the choices; said as it is, with Retry. */
export const CHANGED_TOO_MUCH = 'The answer changed more than your choices; nothing was saved. Try again.'

export const editedSinceStarted = (error: string) => [EDITED_SINCE_STARTED, EDITED_SINCE_UPDATE_STARTED].includes(withoutClass(error))

export const changedTooMuch = (error: string) => withoutClass(error) === CHANGED_TOO_MUCH

/** What leaves the PC, in words: only the parts the run would really send. */
export function cloudText(info: Pick<CompareInfo, 'own_note' | 'other_notes' | 'has_transcript' | 'destination'>): string {
  const parts = [
    info.own_note ? 'your notes' : null,
    info.other_notes > 0 ? 'the added notes' : null,
    info.has_transcript ? 'the transcript' : null,
  ].filter((p) => p != null)
  const list = parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1) ?? ''}` : (parts[0] ?? 'the notes')
  return `${list.charAt(0).toUpperCase()}${list.slice(1)} are sent to ${info.destination ?? 'the cloud'} to write the comparison.`
}

/** What an update with choices sends; the notes themselves went with the comparison. */
export function choicesCloudText(info: Pick<CompareInfo, 'destination'>): string {
  return `The combined summary and the points the notes disagree on are sent to ${info.destination ?? 'the cloud'} to update it.`
}

/** Disagreements without a choice, and how many of those the recording suggests an answer for. */
/** False for a comparison from a service that predates choices. */
export function choicesSupported(comparison: Comparison): boolean {
  const fields: Partial<Pick<Comparison, 'open_choices'>> = comparison
  return (
    typeof fields.open_choices === 'number' && comparison.disagreements.every((d: Partial<Disagreement>) => typeof d.index === 'number')
  )
}

export function openChoices(disagreements: readonly Disagreement[]): { open: number; suggested: number } {
  const open = disagreements.filter((d) => d.choice == null)
  return { open: open.length, suggested: open.filter((d) => d.suggested != null).length }
}

/** The line above the disagreements. */
export function choicesLine(disagreements: readonly Disagreement[]): string {
  const { open, suggested } = openChoices(disagreements)
  if (open === 0) return disagreements.length === 1 ? 'The disagreement is chosen.' : `All ${String(disagreements.length)} are chosen.`
  const left = `${String(open)} left to choose.`
  if (suggested === 0) return left
  return open === 1
    ? `${left} The recording suggests an answer.`
    : `${left} The recording suggests an answer for ${String(suggested)} of them.`
}

/** The comparison with one disagreement's choice changed, and its counts to match. */
export function withChoices(comparison: Comparison, change: (d: Disagreement) => Disagreement['choice']): Comparison {
  const disagreements = comparison.disagreements.map((d) => ({ ...d, choice: change(d) }))
  const { open, suggested } = openChoices(disagreements)
  return { ...comparison, disagreements, open_choices: open, suggested_open: suggested }
}

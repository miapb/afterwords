import type { ActionItem, KnownPerson, LineRange } from '../api/types'
import { formatDayOf } from './format'

export type DueGroup = 'overdue' | 'week' | 'later' | 'none'
export type StateFilter = 'open' | 'done' | 'all'

export const GROUP_TITLES: Record<DueGroup | 'done', string> = {
  overdue: 'Overdue',
  week: 'This week',
  later: 'Later',
  none: 'No date',
  done: 'Done',
}

/** "No owner" in the owner filter; an owner can never be empty, so it cannot clash. */
export const NO_OWNER = ''
/** "Unnamed speakers" in the owner filter; owners are trimmed, so it cannot clash either. */
export const UNNAMED_VOICES = ' unnamed'

const pad = (n: number) => String(n).padStart(2, '0')

/** A local day as YYYY-MM-DD, the form due dates come in. */
export function dayKey(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

/** The Sunday that ends today's week (weeks start on Monday). */
function weekEnd(today: Date): string {
  const end = new Date(today)
  end.setDate(today.getDate() + ((7 - today.getDay()) % 7))
  return dayKey(end)
}

/** The day a person chose or that was said as a date; a day worked out from "Friday" is guessedDay. */
export function setDate(item: ActionItem): string | null {
  return item.due_approximate ? null : (item.due_date ?? null)
}

/** What was said about when, for an item without a set day. */
export function dueHint(item: ActionItem): string | null {
  const said = item.due_text?.trim()
  return said && !setDate(item) ? said : null
}

/** The day worked out from what was said, such as "Friday": a guess, which is shown only beside the words. */
export function guessedDay(item: ActionItem): string | null {
  return item.due_approximate ? (item.due_date ?? null) : null
}

/** What the hint means, in a sentence for whoever points at it or hears it. */
export function hintMeaning(item: ActionItem, today: Date, locale?: string): string | null {
  const hint = dueHint(item)
  const day = guessedDay(item)
  return hint && `Said in the meeting: ${hint}${day ? `. Taken to mean ${formatDay(day, today, locale)}` : ''}`
}

/** The day the item is listed by. A guess counts until it has passed, so it never makes an item overdue. */
export function listedDay(item: ActionItem, today: Date): string | null {
  const guess = guessedDay(item)
  return setDate(item) ?? (guess && guess >= dayKey(today) ? guess : null)
}

export function dueGroup(item: ActionItem, today: Date): DueGroup {
  const date = listedDay(item, today)
  if (!date) return 'none'
  const now = dayKey(today)
  if (date < now) return 'overdue'
  return date <= weekEnd(today) ? 'week' : 'later'
}

export function isOverdue(item: ActionItem, today: Date): boolean {
  return !item.done && dueGroup(item, today) === 'overdue'
}

const byDue = (today: Date) => (a: ActionItem, b: ActionItem) =>
  (listedDay(a, today) ?? '').localeCompare(listedDay(b, today) ?? '') ||
  b.meeting_started_at.localeCompare(a.meeting_started_at) ||
  a.position - b.position

export interface Group {
  key: DueGroup | 'done'
  items: ActionItem[]
}

/**
 * Open items by due, then done ones, latest ticked first; empty groups are left out. `doneAs` holds
 * items ticked or unticked while the list is open, so they stay where they were until it is left.
 */
export function groupItems(items: readonly ActionItem[], today: Date, doneAs: ReadonlyMap<number, boolean> = new Map()): Group[] {
  const open: Record<DueGroup, ActionItem[]> = { overdue: [], week: [], later: [], none: [] }
  const done: ActionItem[] = []
  for (const item of items) {
    if (doneAs.get(item.id) ?? item.done) done.push(item)
    else open[dueGroup(item, today)].push(item)
  }
  const groups: Group[] = (['overdue', 'week', 'later', 'none'] as const).map((key) => ({ key, items: open[key].sort(byDue(today)) }))
  done.sort((a, b) => (b.done_at ?? '').localeCompare(a.done_at ?? '') || byDue(today)(a, b))
  groups.push({ key: 'done', items: done })
  return groups.filter((g) => g.items.length > 0)
}

export function filterItems(
  items: readonly ActionItem[],
  state: StateFilter,
  owner: string | null,
  doneAs: ReadonlyMap<number, boolean> = new Map(),
  meetingId: number | null = null,
): ActionItem[] {
  return items.filter((item) => {
    const done = doneAs.get(item.id) ?? item.done
    if (state === 'open' && done) return false
    if (state === 'done' && !done) return false
    if (meetingId !== null && item.meeting_id !== meetingId) return false
    if (owner === null) return true
    if (owner === UNNAMED_VOICES) return item.owners.some(isUnnamedVoice)
    return owner === NO_OWNER ? !ownerOf(item) : isOf(item, owner)
  })
}

/** The item's owner as shown: one or more people, or a team. Empty when nobody was named for sure. */
export const ownerOf = (item: Pick<ActionItem, 'owner'>) => item.owner?.trim() ?? ''

// Some models write one of the other hyphens in "Anne-Marie", as in plain_hyphens in the service's summary_lines.py.
export const ownerKey = (owner: string) => owner.trim().replace(/[\u2010\u2011]/g, '-').toLocaleLowerCase()

/** Whether the item is this person's, alone or with others. */
export const isOf = (item: Pick<ActionItem, 'owners'>, person: string) => item.owners.some((o) => ownerKey(o) === ownerKey(person))

// Every me_pattern in the service's summary_words.py: how a summary may name the user before their name is known.
const ME = /^(?:me|i|meg|jeg|ich)$/i
const ME_AS_WRITTEN = /^(?:[Ee]g|mig|jag|mich)$/

/** Whether a name stands for the user, in a summary's own words. */
export const isSelf = (name: string) => ME.test(name.trim()) || ME_AS_WRITTEN.test(name.trim())

/** Whether the item is the user's, alone or with others. */
export const isMine = (item: Pick<ActionItem, 'owners'>, people: readonly KnownPerson[]) =>
  item.owners.some(isSelf) || people.some((p) => p.is_me && isOf(item, p.name))

/** The item's owner after one person is renamed, or taken off with null; those they share it with stay. */
export function ownerWithout(item: Pick<ActionItem, 'owners'>, person: string, next: string | null): string | null {
  const names = item.owners.map((o) => (ownerKey(o) === ownerKey(person) ? next : o)).filter((o) => o !== null)
  return names.filter((o, i) => names.findIndex((n) => ownerKey(n) === ownerKey(o)) === i).join(', ') || null
}

/** The people named on the items, once each whatever the case and the hyphen, sorted. */
export function ownersOf(items: readonly ActionItem[]): string[] {
  const found = new Map<string, string>()
  for (const name of items.flatMap((item) => item.owners)) {
    if (!isUnnamedVoice(name) && !found.has(ownerKey(name))) found.set(ownerKey(name), name.trim())
  }
  return [...found.values()].sort((a, b) => a.localeCompare(b))
}

// As in speaker_pattern in the service's summary_words.py.
const UNNAMED = /^(?:(?:speaker|talare|taler|sprecher|intervenante?|locuteur|locutrice|orateur|spreker) \d+(?!\w)|(?:others|andre|övriga|andere|autres|les autres|anderen)$)/i

/** An owner that is a voice nobody has named: "Speaker 1" is someone else in each meeting. Andra is also a first name. */
export const isUnnamedVoice = (owner: string) => UNNAMED.test(owner.trim()) || owner.trim() === 'andra'

export interface PersonChoice {
  name: string
  /** For someone from another meeting: the latest one they were in. */
  from?: string
}

/** A meeting's title and day, to tell meetings of the same name apart. */
export function meetingLabel(title: string, startedAt: string, today = new Date(), locale?: string): string {
  const day = new Date(startedAt)
  return `${title}, ${formatDayOf(day, today, { day: 'numeric', month: 'short' }, locale)}`
}

/**
 * Gives, for a meeting, who its items can be given to: everyone named in the meeting or on its items,
 * the user first, then the people of other meetings, each with where they come from.
 */
export function peoplePicker(people: readonly KnownPerson[], items: readonly ActionItem[]): (meetingId: number) => PersonChoice[] {
  const everyone = new Map<string, { name: string; isMe: boolean; from: string; meetings: Set<number> }>()
  // Both newest first, so the first meeting met is someone's latest.
  for (const p of people) {
    if (isUnnamedVoice(p.name)) continue
    const known = everyone.get(ownerKey(p.name))
    if (known) {
      p.meeting_ids.forEach((id) => known.meetings.add(id))
      known.isMe ||= p.is_me
      continue
    }
    const from = meetingLabel(p.last_meeting_title, p.last_meeting_started_at)
    everyone.set(ownerKey(p.name), { name: p.name, isMe: p.is_me, from, meetings: new Set(p.meeting_ids) })
  }
  for (const item of [...items].sort((a, b) => b.meeting_started_at.localeCompare(a.meeting_started_at))) {
    for (const name of item.owners) {
      if (isUnnamedVoice(name)) continue
      const known = everyone.get(ownerKey(name))
      if (known) known.meetings.add(item.meeting_id)
      else everyone.set(ownerKey(name), { name, isMe: false, from: meetingLabel(item.meeting_title, item.meeting_started_at), meetings: new Set([item.meeting_id]) })
    }
  }
  const sorted = [...everyone.values()].sort((a, b) => Number(b.isMe) - Number(a.isMe) || a.name.localeCompare(b.name))
  return (meetingId) => [
    ...sorted.filter((p) => p.meetings.has(meetingId)).map(({ name }) => ({ name })),
    ...sorted.filter((p) => !p.meetings.has(meetingId)).map(({ name, from }) => ({ name, from })),
  ]
}

export interface MeetingChoice {
  id: number
  label: string
  startedAt: string
}

/** The meetings the items come from, latest first. */
export function meetingsOf(items: readonly ActionItem[], today?: Date): MeetingChoice[] {
  const found = new Map(items.map((i) => [i.meeting_id, i]))
  return [...found.values()]
    .sort((a, b) => b.meeting_started_at.localeCompare(a.meeting_started_at) || b.meeting_id - a.meeting_id)
    .map((i) => ({ id: i.meeting_id, label: meetingLabel(i.meeting_title, i.meeting_started_at, today), startedAt: i.meeting_started_at }))
}

export function openCount(items: readonly ActionItem[] | undefined): number {
  return items?.filter((i) => !i.done).length ?? 0
}

/** Over half a year away, "1 Mar" could be taken for another year's. The weekday makes room for the year. */
const DAYS_WITHOUT_YEAR = 183

export function formatDay(day: string, today: Date, locale?: string): string {
  const [y, m, d] = day.split('-').map(Number)
  const date = new Date(y ?? 0, (m ?? 1) - 1, d ?? 1)
  const isFar = Math.abs(date.getTime() - today.getTime()) > DAYS_WITHOUT_YEAR * 86_400_000
  return new Intl.DateTimeFormat(locale, { day: 'numeric', month: 'short', ...(isFar ? { year: 'numeric' } : { weekday: 'short' }) }).format(date)
}

const inRanges = (i: number, ranges: readonly LineRange[]) => ranges.some((r) => i >= r.start && i < r.end)

/** The summary without the lines its action items stand in for. */
export function withoutLines(markdown: string, ranges: readonly LineRange[] | undefined): string {
  if (!ranges || ranges.length === 0) return markdown
  return markdown
    .split(/\r?\n/)
    .filter((_, i) => !inRanges(i, ranges))
    .join('\n')
}

/** The lines withoutLines leaves out. */
export function linesIn(markdown: string, ranges: readonly LineRange[] | undefined): string {
  if (!ranges || ranges.length === 0) return ''
  return markdown
    .split(/\r?\n/)
    .filter((_, i) => inRanges(i, ranges))
    .join('\n')
}

import type { Sleep } from '../api/types'
import { formatDateTime, formatTime } from './format'

const sameDay = (a: Date, b: Date) => a.toDateString() === b.toDateString()

/** "9:12 to 9:31 AM": the half of the day once, where the clock says it after the time. */
function fromTo(from: Date, to: Date, locale?: string): string {
  if (!sameDay(from, to)) return `${formatTime(from, locale)} to ${formatDateTime(to, locale)}`
  const parts = (date: Date) => new Intl.DateTimeFormat(locale, { timeStyle: 'short' }).formatToParts(date)
  const half = parts(from).at(-1)
  const same = half?.type === 'dayPeriod' && half.value === parts(to).at(-1)?.value
  const first = same ? parts(from).slice(0, -1).map((p) => p.value).join('').trim() : formatTime(from, locale)
  return `${first} to ${formatTime(to, locale)}`
}

/** What the meeting's page says about the time that the PC slept. */
export function sleptText(sleeps: readonly Sleep[], written: boolean, locale?: string): string {
  if (sleeps.length > 2) {
    return `The PC slept ${String(sleeps.length)} times, so those parts were not recorded.${written ? ' The transcript shows where.' : ''}`
  }
  const spans = sleeps.map((sleep) => `from ${fromTo(new Date(sleep.started_at), new Date(sleep.ended_at), locale)}`)
  return `The PC slept ${spans.join(' and ')}, so ${sleeps.length > 1 ? 'those parts were' : 'that part was'} not recorded.`
}

/** The same at its place in the transcript. */
export function sleptHere(sleep: Sleep, locale?: string): string {
  const time = new Intl.DateTimeFormat(locale, { timeStyle: 'short' })
  return `The PC slept ${time.formatRange(new Date(sleep.started_at), new Date(sleep.ended_at))}. Not recorded.`
}

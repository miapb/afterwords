import type { Sleep } from '../api/types'
import { formatDateTime, formatTime } from './format'

const sameDay = (a: Date, b: Date) => a.toDateString() === b.toDateString()

/** What the meeting's page says about the time that the PC slept. */
export function sleptText(sleeps: readonly Sleep[], locale?: string): string {
  if (sleeps.length > 2) {
    return `The PC slept ${String(sleeps.length)} times, so those parts were not recorded. The transcript shows where.`
  }
  const spans = sleeps.map((sleep) => {
    const from = new Date(sleep.started_at)
    const to = new Date(sleep.ended_at)
    return `from ${formatTime(from, locale)} to ${sameDay(from, to) ? formatTime(to, locale) : formatDateTime(to, locale)}`
  })
  return `The PC slept ${spans.join(' and ')}, so ${sleeps.length > 1 ? 'those parts were' : 'that part was'} not recorded.`
}

/** The same at its place in the transcript. */
export function sleptHere(sleep: Sleep, locale?: string): string {
  const time = new Intl.DateTimeFormat(locale, { timeStyle: 'short' })
  return `The PC slept ${time.formatRange(new Date(sleep.started_at), new Date(sleep.ended_at))}. Not recorded.`
}

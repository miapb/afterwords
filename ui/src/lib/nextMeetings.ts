import type { CalendarMeeting } from '../api/types'

// As in the service: people start a little before the meeting does.
const EARLY_MS = 5 * 60_000

const midnight = (date: Date, daysOn = 0) => new Date(date.getFullYear(), date.getMonth(), date.getDate() + daysOn).getTime()

export const isOver = (meeting: CalendarMeeting, now: Date) => new Date(meeting.end) <= now
export const isOn = (meeting: CalendarMeeting, now: Date) => new Date(meeting.start) <= now && !isOver(meeting, now)

/** Whether a recording that starts now can be of this meeting. */
export const canBeRecorded = (meeting: CalendarMeeting, now: Date) =>
  new Date(meeting.start).getTime() - EARLY_MS <= now.getTime() && !isOver(meeting, now)

/** "Now", "Today", "Tomorrow" or the day itself. */
export function whenText(meeting: CalendarMeeting, now: Date, locale?: string): string {
  if (isOn(meeting, now)) return 'Now'
  const start = new Date(meeting.start)
  if (start.getTime() < midnight(now, 1)) return 'Today'
  if (start.getTime() < midnight(now, 2)) return 'Tomorrow'
  // Within a week, so without the year.
  return start.toLocaleDateString(locale, { weekday: 'long', day: 'numeric', month: 'long' })
}

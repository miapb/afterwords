const pad = (n: number) => String(n).padStart(2, '0')

/** Elapsed recording time: 4:07, 12:30, 1:02:09. */
export function formatClock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`
}

/** Transcript timestamps, same shape as the clock. */
export const formatTimestamp = formatClock

/** Meeting length: "under 1 min", "42 min", "1 h 05 min". */
export function formatLength(ms: number | null | undefined): string {
  if (ms == null || ms < 0) return ''
  const minutes = Math.round(ms / 60000)
  if (minutes < 1) return 'under 1 min'
  if (minutes < 60) return `${minutes} min`
  return `${Math.floor(minutes / 60)} h ${pad(minutes % 60)} min`
}

/** The time as the PC writes it, 12 or 24 hours, the same way as in formatDateTime. */
export function formatTime(date: Date, locale?: string): string {
  return new Intl.DateTimeFormat(locale, { timeStyle: 'short' }).format(date)
}

export function formatDateTime(date: Date, locale?: string): string {
  return new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

export function formatDate(date: Date, locale?: string): string {
  return new Intl.DateTimeFormat(locale, { dateStyle: 'medium' }).format(date)
}

export const isOtherYear = (date: Date, today: Date) => date.getFullYear() !== today.getFullYear()

/** A meeting's day in the chosen parts, with its year when that is not this year. */
export function formatDayOf(date: Date, today: Date, parts: Intl.DateTimeFormatOptions, locale?: string): string {
  const year = isOtherYear(date, today) ? 'numeric' : undefined
  return new Intl.DateTimeFormat(locale, { ...parts, year }).format(date)
}

export function formatPercent(fraction: number): string {
  return `${Math.round(Math.min(1, Math.max(0, fraction)) * 100)}%`
}

/** Tag names as plain text, the rest counted: "Planning, Team +2". */
export function tagText(tags: readonly { name: string }[], max = 2): string {
  const shown = tags.slice(0, max).map((t) => t.name).join(', ')
  return tags.length > max ? `${shown} +${tags.length - max}` : shown
}

const languageNames = new Intl.DisplayNames(['en'], { type: 'language', fallback: 'none' })

/** The language of a meeting by its name: "sv" is "Swedish". Both kinds of written Norwegian are "Norwegian". */
export function languageName(code: string): string {
  if (code === 'nb' || code === 'nn') return 'Norwegian'
  try {
    return languageNames.of(code) ?? code
  } catch {
    // Not a language code at all.
    return code
  }
}

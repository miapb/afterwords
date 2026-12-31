import type { End, Recording } from './recorder.ts'

export const durationMs = (recording: Recording) => recording.samples / 16

/** `4:07` or `1:02:33`. */
export function clock(ms: number): string {
  const seconds = Math.floor(ms / 1000)
  const two = (value: number) => String(value).padStart(2, '0')
  const [h, m, s] = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
  return h > 0 ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`
}

/** `Wed 30 Dec 2026, 19:38`, also the name of a shared file. */
export function startedAt(recording: Recording): string {
  const date = new Date(recording.started_at)
  const day = date.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
  return `${day.replace(',', '')}, ${date.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}`
}

const ENDS: Record<End, string | null> = {
  stopped: null,
  'disk-full': 'Stopped because the phone was full.',
  'time-limit': 'Stopped at 8 hours, the longest AfterWords can use.',
  'file-error': 'Stopped because the phone could not save more.',
  closed: 'Recovered. The recording stopped because AfterWords was closed.',
}

/** What the person should know about a recording, besides when it was and how long. */
export function remarks(recording: Recording): string[] {
  const pauses = recording.gaps.filter((gap) => gap.kind === 'paused')
  const paused = pauses.reduce((sum, gap) => sum + gap.ms, 0)
  return [
    ENDS[recording.end],
    pauses.length > 0
      ? `Paused ${pauses.length === 1 ? 'once' : `${pauses.length} times`} because the microphone was in use or switched off, ${clock(paused)} in all.`
      : null,
    recording.lost_ms > 0 ? lost(recording.lost_ms) : null,
  ].filter((remark) => remark !== null)
}

export const lost = (ms: number) => `Lost sound: ${(ms / 1000).toFixed(1)} seconds.`

const ERRORS: Record<string, string> = {
  'microphone-busy': 'Something else uses the microphone, such as a call, or it is switched off for all apps. Try again after that.',
  'disk-full': 'The phone is full. Delete something, then try again.',
  'no-sound': 'No sound came in, so there is nothing to save. Try again.',
  'cannot-play': 'This recording can’t be played. Share it instead, to try it on the PC.',
  'not-found': 'This recording is gone.',
  'no-network': 'The download stopped. Check the internet connection, then press Download again. It goes on where it was.',
  'model-damaged': 'The speech model arrived damaged. Download it again.',
  model: 'The speech model could not be opened. The phone may have too little free memory. Close other apps, then try again.',
}

/** The recorder answers with a fixed word when something fails. */
export const explain = (error: unknown): string =>
  (typeof error === 'string' ? ERRORS[error] : undefined) ?? 'That didn’t work. Try again. If it keeps failing, share the log.'

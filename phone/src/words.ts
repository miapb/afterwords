import type { End, Recording } from './recorder.ts'
import type { Speech } from './speech.ts'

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

const BRITISH = 'en-GB'

/** `Today, 16:40`, `Monday, 18:40` or `22 December, 18:40`. */
export function when(recording: Recording): string {
  const date = new Date(recording.started_at)
  const now = new Date()
  const midnight = (day: Date) => new Date(day).setHours(0, 0, 0, 0)
  // Rounded, because a day is an hour longer or shorter when the clocks change.
  const ago = Math.round((midnight(now) - midnight(date)) / 86_400_000)
  const year = date.getFullYear() === now.getFullYear() ? undefined : 'numeric'
  const day =
    ago === 0
      ? 'Today'
      : ago === 1
        ? 'Yesterday'
        : ago > 1 && ago < 7
          ? date.toLocaleDateString(BRITISH, { weekday: 'long' })
          : date.toLocaleDateString(BRITISH, { day: 'numeric', month: 'long', year })
  return `${day}, ${date.toLocaleTimeString(BRITISH, { hour: '2-digit', minute: '2-digit' })}`
}

/** `42 sec`, `47 min` or `1 h 3 min`. */
export function lengthOf(ms: number): string {
  if (ms < 60_000) return `${Math.floor(ms / 1000)} sec`
  const minutes = Math.floor(ms / 60_000)
  if (minutes < 60) return `${minutes} min`
  return minutes % 60 === 0 ? `${minutes / 60} h` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

export const megabytes = (bytes: number) => Math.round(bytes / 1e6)

/** What still has to happen with the transcript. Nothing when it is done. */
export function stage(id: string, state: Speech | null): string | null {
  if (!state || state.written.includes(id)) return null
  if (state.writing === id) return `Writing the transcript, ${Math.floor(state.progress * 100)} %`
  if (state.failed[id]) return 'The transcript stopped'
  return state.modelHere ? 'Waiting for its transcript' : 'No transcript yet'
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
  run: 'The speech model stopped in the middle of this recording.',
  'no-sound': 'No sound came in, so there is nothing to save. Try again.',
  'cannot-play': 'This recording can’t be played. Share it instead, to try it on the PC.',
  'not-found': 'This recording is gone.',
  'no-network': 'The download stopped. Check the internet connection, then press Download. It goes on where it was.',
  'model-damaged': 'The speech model arrived damaged. Download it again.',
  model: 'The speech model could not be opened. The phone may have too little free memory. Close other apps, then try again.',
}

/** The recorder answers with a fixed word when something fails. */
export const explain = (error: unknown): string =>
  (typeof error === 'string' ? ERRORS[error] : undefined) ?? 'That didn’t work. Try again. If it keeps failing, share the log.'

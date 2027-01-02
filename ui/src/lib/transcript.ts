import type { StateSnapshot } from '../api/types'
import type { SoundTo } from './speechService'

export interface Line {
  id: number
  start_ms: number
  end_ms: number
  text: string
  speaker: string | null
  /** Said just now and not in the transcript yet: the words can still change. */
  newest?: boolean
}

/** The transcript of a running recording, with the newest words at the times they were said. */
export function withNewest(lines: readonly Line[], newest: readonly Omit<Line, 'id' | 'newest'>[]): readonly Line[] {
  if (newest.length === 0) return lines
  // Below 0, as ids of the transcript are above it.
  const added = newest.map((line, i) => ({ ...line, id: -1 - i, newest: true }))
  return [...lines, ...added].sort((a, b) => a.start_ms - b.start_ms)
}

const LAST_PART = 'The last part is added after you stop.'

/** What the panel says above the transcript of a running recording. */
export function liveNote(recording: StateSnapshot['recording'] | undefined, service: SoundTo | null): string {
  switch (recording?.live_transcript) {
    case 'starting':
      return 'The transcript appears here while you record.'
    case 'on':
      return recording.live_keeps_up
        ? `Live. The grey words are the newest, and can still change. ${LAST_PART}`
        : `Live, about half a minute behind. ${recording.live_newest?.length ? 'Grey words can still change. ' : ''}${LAST_PART}`
    case 'ended':
      return 'This PC could not keep up with the recording. The rest is written after you stop.'
    default:
      return service
        ? `After you stop recording, the sound is sent to ${service.name}, which writes the transcript.`
        : 'The transcript is written after you stop recording.'
  }
}

export interface Paragraph {
  speaker: string | null
  start_ms: number
  lines: Line[]
}

// Shorter pieces than format_transcript in the service's core/merge.py gives the summary engine: on the
// screen the times are how a person finds their place.
const JOIN_GAP_MS = 2000
const PIECE_MS = 10_000
const MAX_CHARS = 300
// A quote or a bracket can close after the full stop.
const SENTENCE_END = /[.!?…][\s"'”“’»«)\]]*$/

/** Whether most of the line was said after this place: a line can begin a little too early. */
export const isAfter = (line: Line, at_ms: number) => (line.start_ms + line.end_ms) / 2 >= at_ms

/** The lines in pieces with one time each. What is there keeps its pieces when more is said after it.
 * A piece ends at each of `breaks`, the places in the recording where something is missing. */
export function paragraphs(lines: readonly Line[], breaks: readonly number[] = []): Paragraph[] {
  const out: Paragraph[] = []
  let chars = 0
  let end = 0
  for (const line of lines) {
    const last = out.at(-1)
    const before = last?.lines.at(-1)
    const broken = breaks.some((at) => before != null && !isAfter(before, at) && isAfter(line, at))
    const talksOn = last?.speaker === line.speaker && line.start_ms - end < JOIN_GAP_MS && !broken
    if (last && talksOn && chars + 1 + line.text.length <= MAX_CHARS && !saidEnough(last, line.start_ms)) {
      last.lines.push(line)
      chars += 1 + line.text.length
      end = Math.max(end, line.end_ms)
    } else {
      out.push({ speaker: line.speaker, start_ms: line.start_ms, lines: [line] })
      chars = line.text.length
      end = line.end_ms
    }
  }
  return out
}

function saidEnough(paragraph: Paragraph, now_ms: number): boolean {
  return now_ms - paragraph.start_ms >= PIECE_MS && SENTENCE_END.test(paragraph.lines.at(-1)?.text ?? '')
}

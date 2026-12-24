import type { StateSnapshot } from '../api/types'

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
export function liveNote(recording: StateSnapshot['recording'] | undefined): string {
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
      return 'The transcript is written after you stop recording.'
  }
}

export interface Paragraph {
  speaker: string | null
  start_ms: number
  lines: Line[]
}

// The same rule as format_transcript in the service's core/merge.py.
const JOIN_GAP_MS = 2000
const MAX_CHARS = 600

export function paragraphs(lines: readonly Line[]): Paragraph[] {
  const out: Paragraph[] = []
  let chars = 0
  let end = 0
  for (const line of lines) {
    const last = out.at(-1)
    const joins =
      last?.speaker === line.speaker && line.start_ms - end < JOIN_GAP_MS && chars + 1 + line.text.length <= MAX_CHARS
    if (last && joins) {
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

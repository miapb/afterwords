import type { TranscriptLine, WhereSaid } from '../../api/types'
import { cx } from '../../lib/cx'
import { formatTimestamp } from '../../lib/format'
import { saidPlaces, type Doubt } from '../../lib/whereSaid'
import styles from './WhereSaid.module.css'

interface PlacesProps {
  said: WhereSaid | null | undefined
  /** What was said there, for the buttons' names. */
  about: string
  onOpenLine: (segmentId: number) => void
}

/** When a task or a decision was said; each time opens the transcript there. Goes after the text, on its line. */
export function SaidPlaces({ said, about, onOpenLine }: PlacesProps) {
  return saidPlaces(said).map((line) => (
    <button
      key={line.segment_id}
      type="button"
      className={cx(styles.place, 'num', 'press')}
      aria-label={`Open the transcript at ${formatTimestamp(line.start_ms)}: ${about}`}
      title={spoken(line)}
      onClick={() => onOpenLine(line.segment_id)}
    >
      {formatTimestamp(line.start_ms)}
    </button>
  ))
}

const spoken = (line: TranscriptLine) => (line.speaker ? `${line.speaker}: ${line.text}` : line.text)

/** What the transcript does not show, for the person to check: a quiet line under the text, not a warning. */
export function Doubts({ id, doubts }: { id?: string; doubts: readonly Doubt[] }) {
  if (doubts.length === 0) return null
  return (
    <span id={id} className={styles.doubts}>
      {doubts.map(({ check, why }) => (
        <span key={check}>
          <strong className={styles.check}>{check}:</strong> {why}{' '}
        </span>
      ))}
    </span>
  )
}

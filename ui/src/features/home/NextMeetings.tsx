import { useCalendar } from '../../api/queries'
import type { RecordAs } from '../../api/types'
import { Button } from '../../components/Button'
import { formatTime } from '../../lib/format'
import { canBeRecorded, isOver, whenText } from '../../lib/nextMeetings'
import { useMinute } from '../../lib/useMinute'
import styles from './Home.module.css'

const SHOWN = 4

/** What the connected calendar has next. Nothing without a calendar. */
export function NextMeetings({ onRecord }: { onRecord: ((how: RecordAs) => void) | null }) {
  const now = useMinute()
  const calendar = useCalendar().data
  if (!calendar?.connected || (!calendar.read_at && !calendar.problem)) return null
  const next = calendar.meetings.filter((m) => !isOver(m, now)).slice(0, SHOWN)
  return (
    <section className={styles.group} aria-labelledby="home-next">
      <h2 id="home-next" className={styles.heading}>
        Next meetings
      </h2>
      <div className={styles.box}>
        {next.length > 0 && (
          <ul className={styles.nextList}>
            {next.map((m) => (
              <li key={m.id} className={styles.next}>
                <span className={`${styles.time} num`}>{formatTime(new Date(m.start))}</span>
                <span className={styles.text}>
                  <span className={styles.nextTitle}>{m.title || 'No title'}</span>
                  <span className={styles.meta}>{whenText(m, now)}</span>
                </span>
                {onRecord && canBeRecorded(m, now) && (
                  <Button aria-label={`Record ${m.title || 'the meeting without a title'}`} onClick={() => onRecord({ calendar_meeting_id: m.id })}>
                    <span className={styles.recordDot} aria-hidden="true" />
                    Record
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
        {next.length === 0 && !calendar.problem && <p className={styles.none}>Nothing in the next seven days.</p>}
        {calendar.problem && (
          <p className={styles.none}>
            Your calendar could not be read just now. <a href="#/settings/calendar">See why</a>
          </p>
        )}
      </div>
    </section>
  )
}

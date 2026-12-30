import type { MeetingDetail } from '../../api/types'
import type { MeetingState } from '../../lib/status'
import { SERIES_ROW_ID, SeriesPicker } from '../decisions/SeriesPicker'
import { TypePicker } from '../meetingTypes/TypePicker'
import styles from './MeetingDetails.module.css'
import { Participants } from './Participants'
import { TagPicker } from './TagPicker'

/** What is set on the meeting itself, as labelled rows under its title. */
export function MeetingDetails({ detail, state }: { detail: MeetingDetail; state: MeetingState }) {
  const { meeting, speakers } = detail
  return (
    <dl className={styles.rows}>
      <div className={styles.row}>
        <dt className={styles.label}>Tags</dt>
        <dd className={styles.value}>
          <TagPicker meeting={meeting} />
        </dd>
      </div>
      <div className={styles.row}>
        <dt className={styles.label}>Series</dt>
        <dd id={SERIES_ROW_ID} className={styles.value}>
          <SeriesPicker meeting={meeting} />
        </dd>
      </div>
      {/* The type decides the summary, which only a recording gets. */}
      {meeting.recorded && (
        <div className={styles.row}>
          <dt className={styles.label}>Type</dt>
          <dd className={styles.value}>
            <TypePicker meeting={meeting} />
          </dd>
        </div>
      )}
      <div className={styles.row}>
        <dt className={styles.label}>Participants</dt>
        <dd className={styles.value}>
          <Participants meeting={meeting} state={state} speakers={speakers} mentioned={detail.mentioned_labels} invited={detail.invited} />
        </dd>
      </div>
    </dl>
  )
}

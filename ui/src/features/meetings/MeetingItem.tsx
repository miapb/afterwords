import type { Job, Meeting, RecordingStatus } from '../../api/types'
import { ProgressBar } from '../../components/ProgressBar'
import { cx } from '../../lib/cx'
import { formatTime } from '../../lib/format'
import { meetingState, workingText, type MeetingState } from '../../lib/status'
import { tagColor } from '../../lib/tagColor'
import styles from './MeetingItem.module.css'

interface Props {
  meeting: Meeting
  liveJob: Job | undefined
  /** How the recorder stands, when it is this meeting's. */
  recorder: RecordingStatus['state'] | undefined
  selected: boolean
  /** The list is one Tab stop; only this row is reachable with Tab. */
  tabStop: boolean
  onSelect: () => void
  onMenu: (x: number, y: number) => void
  onFocus: () => void
}

const MAX_DOTS = 3

export function MeetingItem({ meeting, liveJob, recorder, selected, tabStop, onSelect, onMenu, onFocus }: Props) {
  const state = meetingState(meeting, liveJob)
  const tags = meeting.tags.map((t) => t.name).join(', ')
  return (
    <button
      type="button"
      data-meeting={meeting.id}
      className={cx(styles.item, selected && styles.selected, 'press')}
      aria-current={selected ? 'true' : undefined}
      tabIndex={tabStop ? 0 : -1}
      onClick={onSelect}
      onFocus={onFocus}
      onContextMenu={(event) => {
        event.preventDefault()
        // Opened from the keyboard there is no pointer, so it goes under the row.
        const row = event.currentTarget.getBoundingClientRect()
        const byKey = event.clientX === 0 && event.clientY === 0
        onMenu(byKey ? row.left + 12 : event.clientX, byKey ? row.bottom : event.clientY)
      }}
    >
      {/* The title is read out first; the style puts the time before it. */}
      <span lang={meeting.text_language ?? undefined} className={styles.title}>{meeting.title}</span>{' '}
      <span className={cx(styles.time, 'num')}>{formatTime(new Date(meeting.started_at))}</span>{' '}
      {tags && (
        <span className={styles.tags} title={tags}>
          {meeting.tags.slice(0, MAX_DOTS).map((tag) => (
            <span key={tag.id} className={styles.tagDot} style={{ background: tagColor(tag) }} aria-hidden="true" />
          ))}
          <span className="visually-hidden">{tags}</span>
        </span>
      )}{' '}
      <span className={styles.below}>
        {!meeting.recorded && <span className={styles.status}>No recording</span>}
        <Status state={state} recorder={recorder} />
      </span>
    </button>
  )
}

function Status({ state, recorder }: { state: MeetingState; recorder: Props['recorder'] }) {
  switch (state.kind) {
    case 'done':
      return null
    case 'recording':
      return (
        <span className={cx(styles.status, styles.strong)}>
          <span className={cx(styles.dot, recorder === 'paused' || recorder === 'stopped' ? styles.dotMuted : styles.dotLive)} aria-hidden="true" />
          {recorder === 'paused' ? 'Paused' : recorder === 'stopped' ? 'Stopped' : 'Recording'}
        </span>
      )
    case 'queued':
      return (
        <span className={styles.status}>
          <span className={cx(styles.dot, styles.dotMuted)} aria-hidden="true" />
          {state.model ? 'Waits for the model' : state.redo ? 'Summary redo queued' : state.labels ? 'Speaker labels queued' : 'Queued'}
        </span>
      )
    case 'comparing':
      return (
        <span className={styles.status}>
          <span className={cx(styles.dot, state.queued ? styles.dotMuted : styles.dotAccent)} aria-hidden="true" />
          {state.queued ? 'Comparison queued' : 'Comparing notes'}
        </span>
      )
    case 'processing':
      return (
        <span className={styles.status}>
          <span className={cx(styles.dot, styles.dotAccent)} aria-hidden="true" />
          <span>{workingText(state.redo ? 'Redoing summary' : state.listStep, '', state.measured)}</span>
          <span className={styles.progress}>
            <ProgressBar value={state.progress} label={`${state.listStep} progress`} working={!state.measured} />
          </span>
          {state.percent && <span className="num">{state.percent}</span>}
        </span>
      )
    case 'failed':
      return (
        <span className={cx(styles.status, styles.strong)}>
          <span className={cx(styles.dot, state.stopped ? styles.dotMuted : styles.dotWarm)} aria-hidden="true" />
          {state.stopped
            ? 'Transcription stopped'
            : state.summary
              ? 'Summary failed, retry'
              : state.again
                ? 'Transcribing again failed'
                : state.labels
                  ? 'Speaker labels failed'
                  : `Failed${state.step ? ` at ${state.step.toLowerCase()}` : ''}`}
        </span>
      )
  }
}

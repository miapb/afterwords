import { useRef, useState } from 'react'
import { useDevices, type Live } from '../../api/queries'
import { errorText } from '../../api/errors'
import type { RecordAs } from '../../api/types'
import { Icon } from '../../components/Icon'
import { Popover } from '../../components/Popover'
import { cx } from '../../lib/cx'
import { isPhone } from '../../lib/system'
import { NewMeetingForm } from './NewMeetingForm'
import { NEW_MEETING_LABEL } from './newMeetingLabel'
import styles from './RecordButton.module.css'
import { barFloats, recorderKind } from './recorderKind'
import { StartMenu } from './StartMenu'

interface Props {
  live: Live
  /** At the top of the side menu, or small in the top bar while the side menu is away. */
  place: 'side' | 'bar'
  /** Starts with the defaults from the settings, as a general meeting unless a type or series was picked. */
  onStart: (how?: RecordAs) => void
  starting: boolean
  startError: unknown
  /** Clears both errors. */
  onDismissError: () => void
  onOpenSettings: (section: string) => void
  onImport: () => void
  onCreated: (meetingId: number) => void
  /** Makes a meeting to compare notes in, at once. */
  onCompare: () => void
  comparing: boolean
  compareError: unknown
}

interface OuterProps extends Props {
  /** False during the setup, which offers no recording. */
  offersRecording: boolean
}

/**
 * The one button that starts a meeting. One click records; the arrow has the series and types to record in, and
 * the ways without a recording. While a recording runs, its own bar has the controls and only those ways are left.
 */
export function RecordButton({ offersRecording, ...props }: OuterProps) {
  const records = offersRecording && !barFloats(props.live)
  // Taken away whole, so that an open form does not come back by itself after the recording.
  if (!records && props.place === 'bar') return null
  return <Start {...props} records={records} />
}

function Start({ live, place, records, onStart, starting, startError, onDismissError, onOpenSettings, onImport, onCreated, onCompare, comparing, compareError }: Props & { records: boolean }) {
  const devices = useDevices()
  const [formOpen, setFormOpen] = useState(false)
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)

  const kind = recorderKind(live)
  const noMicrophone = devices.data?.available === false
  const ready = records && kind === 'idle' && !noMicrophone
  // On a phone the button that records is at the bottom of the screen.
  const hasButton = records && !isPhone()
  const look = cx(styles.button, hasButton && ready && styles.primary, place === 'bar' && styles.small)
  // Why an earlier start failed says nothing about the recording that runs now.
  // A phone says it on every page, see `CannotRecord`.
  const startFailed = records && !isPhone() ? startError : null
  const error = startFailed ?? compareError

  const start = (how?: RecordAs) => {
    setFormOpen(false)
    onStart(how)
  }
  const closeForm = () => {
    setFormOpen(false)
    trigger.current?.focus()
  }

  return (
    <div className={cx(styles.place, place === 'bar' && styles.inBar)}>
      <div className={cx(styles.split, !hasButton && styles.whole)} ref={anchor}>
        {hasButton &&
          (ready ? (
            <button type="button" className={cx(look, styles.main, 'press')} onClick={() => start()} disabled={starting}>
              <span className={styles.dot} aria-hidden="true" />
              <span className={styles.words}>{starting ? 'Starting…' : 'New recording'}</span>
            </button>
          ) : kind === 'idle' ? (
            <button
              type="button"
              className={cx(look, styles.main, 'press')}
              title={devices.data?.reason ?? undefined}
              onClick={() => onOpenSettings('recording')}
            >
              <span className={styles.words}>Microphone not available</span>
            </button>
          ) : (
            <span className={cx(look, styles.main, styles.waiting)} title={kind === 'unknown' && live.error ? errorText(live.error) : undefined}>
              <span className={styles.words}>{kind === 'unknown' ? 'Recording state unknown' : 'Connecting to the service…'}</span>
            </span>
          ))}
        <StartMenu
          className={place === 'side' ? styles.under : undefined}
          buttonClassName={cx(look, hasButton && styles.arrow)}
          wordsClassName={styles.words}
          triggerRef={trigger}
          alignEnd={place === 'side'}
          alone={!hasButton}
          records={ready}
          starting={starting}
          onStart={start}
          onOpen={() => setFormOpen(false)}
          onNotes={() => {
            onDismissError()
            setFormOpen(true)
          }}
          onImport={onImport}
          comparing={comparing}
          onCompare={onCompare}
        />
        {formOpen && (
          <Popover label={NEW_MEETING_LABEL} anchor={anchor} trigger={trigger} className={place === 'side' ? styles.fill : styles.form} onClose={() => setFormOpen(false)}>
            <NewMeetingForm
              onCancel={closeForm}
              onCreated={(id) => {
                closeForm()
                onCreated(id)
              }}
            />
          </Popover>
        )}
      </div>
      {error != null && (
        <div className={styles.error}>
          <p role="alert">
            {startFailed == null && 'Not created: '}
            {errorText(error)}
          </p>
          {place === 'bar' && (
            <button
              type="button"
              className={cx(styles.dismiss, 'press')}
              aria-label="Dismiss"
              onClick={onDismissError}
            >
              <Icon name="close" size={12} />
            </button>
          )}
        </div>
      )}
    </div>
  )
}

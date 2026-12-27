import { useDevices, type Live } from '../../api/queries'
import { errorText } from '../../api/errors'
import type { RecordAs } from '../../api/types'
import { Icon } from '../../components/Icon'
import { cx } from '../../lib/cx'
import styles from './RecordButton.module.css'
import { RecordAsMenu } from './RecordAsMenu'
import { barFloats, recorderKind } from './recorderKind'

interface Props {
  live: Live
  /** Under New meeting in the side menu, or small in the top bar while the side menu is away. */
  place: 'side' | 'bar'
  /** Starts with the defaults from the settings, as a general meeting unless a type or series was picked. */
  onStart: (how?: RecordAs) => void
  starting: boolean
  startError: unknown
  onDismissError: () => void
  onOpenSettings: (section: string) => void
}

/** Starts a recording with one click, from outside the page's content. Gives way to the bar of a running one. */
export function RecordButton({ live, place, onStart, starting, startError, onDismissError, onOpenSettings }: Props) {
  const devices = useDevices()
  if (barFloats(live)) return null
  const kind = recorderKind(live)
  const look = cx(styles.button, place === 'bar' && styles.small)
  return (
    <div className={cx(styles.place, place === 'bar' && styles.inBar)}>
      {kind === 'connecting' ? (
        <span className={cx(look, styles.waiting)}>Connecting to the service…</span>
      ) : kind === 'unknown' ? (
        <span className={cx(look, styles.waiting)} title={live.error ? errorText(live.error) : undefined}>
          Recording state unknown
        </span>
      ) : devices.data?.available === false ? (
        <button type="button" className={cx(look, 'press')} title={devices.data.reason ?? undefined} onClick={() => onOpenSettings('recording')}>
          Microphone not available
        </button>
      ) : (
        <div className={styles.split}>
          <button type="button" className={cx(look, styles.main, 'press')} onClick={() => onStart()} disabled={starting}>
            <span className={styles.dot} aria-hidden="true" />
            {starting ? 'Starting…' : 'New recording'}
          </button>
          <RecordAsMenu className={place === 'side' ? styles.under : undefined} buttonClassName={cx(look, styles.as)} alignEnd={place === 'side'} disabled={starting} onStart={onStart} />
        </div>
      )}
      {startError != null && (
        <div className={styles.error}>
          <p role="alert">{errorText(startError)}</p>
          {place === 'bar' && (
            <button type="button" className={cx(styles.dismiss, 'press')} aria-label="Dismiss" onClick={onDismissError}>
              <Icon name="close" size={12} />
            </button>
          )}
        </div>
      )}
    </div>
  )
}

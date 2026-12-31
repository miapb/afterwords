import { use, useId, useState } from 'react'
import { errorText } from '../../api/errors'
import { useBackup, useStartBackup } from '../../api/queries'
import { OpenSettingsContext } from '../../app/openSettings'
import { Button } from '../../components/Button'
import { Icon } from '../../components/Icon'
import { reminderText } from '../../lib/backup'
import { cx } from '../../lib/cx'
import { isPhone } from '../../lib/system'
import styles from './BackupReminder.module.css'

export const REMINDER_SNOOZE_KEY = 'meetingnotes.backupReminderSnoozedUntil'
const SNOOZE_MS = 24 * 60 * 60_000

function readSnooze(): number {
  try {
    return Number(window.localStorage.getItem(REMINDER_SNOOZE_KEY)) || 0
  } catch {
    return 0
  }
}

/** Shown when there are meetings and no full backup finished in the last 7 days. */
export function BackupReminder() {
  const status = useBackup()
  const start = useStartBackup()
  const openSettings = use(OpenSettingsContext)
  const titleId = useId()
  const [snoozedUntil, setSnoozedUntil] = useState(readSnooze)
  const [message, setMessage] = useState('')
  const data = status.data
  // Compared with the time of the last fetch, which comes every few minutes: the reminder returns by itself.
  const damaged = data?.damaged === true
  // A phone has no backups yet.
  const shown = !isPhone() && data != null && !damaged && data.remind && !data.running && status.dataUpdatedAt >= snoozedUntil

  const folderProblem = data?.folder ? data.folder_problem : null
  // The title says what failed: in a low window it is all there is room for.
  const problem = start.isError
    ? 'The backup could not start'
    : data?.last_failure
      ? 'The last backup failed'
      : folderProblem
        ? 'Backups cannot be made now'
        : null
  const title = problem ?? 'Back up your meetings'

  const snooze = () => {
    const until = Date.now() + SNOOZE_MS
    setSnoozedUntil(until)
    try {
      window.localStorage.setItem(REMINDER_SNOOZE_KEY, String(until))
    } catch {
      // Kept for this session only.
    }
    setMessage('The backup reminder comes back tomorrow.')
  }

  const backUp = () => {
    if (start.isPending) return
    start.mutate(undefined, {
      onSuccess: () => setMessage('Backup started. Settings show how far it is.'),
    })
  }

  return (
    <>
      {damaged && (
        <section className={cx(styles.reminder, styles.failed)} aria-labelledby={titleId} role="alert">
          <p id={titleId} className={styles.title}>
            Your meetings file is damaged
          </p>
          {isPhone() ? (
            <p className={styles.text}>Some meetings may not open. Don’t remove AfterWords: the meetings that still open would go too.</p>
          ) : (
            <>
              <p className={styles.text}>Some meetings may not open. Restore a copy from before the damage.</p>
              <div className={styles.actions}>
                <Button size="sm" onClick={() => openSettings('backup')}>
                  Restore a copy
                </Button>
              </div>
            </>
          )}
        </section>
      )}
      {shown && (
        <section className={cx(styles.reminder, problem && styles.failed)} aria-labelledby={titleId}>
          <div className={styles.head}>
            <p id={titleId} className={styles.title}>
              {title}
            </p>
            <button
              type="button"
              className={cx(styles.close, 'press')}
              aria-label="Hide until tomorrow"
              title="Hide until tomorrow"
              onClick={snooze}
            >
              <Icon name="close" size={14} />
            </button>
          </div>
          <p className={styles.text}>{reminderText(data)}</p>
          <div className={styles.actions}>
            {data.folder !== '' && data.folder_problem == null ? (
              <Button size="sm" aria-disabled={start.isPending} onClick={backUp}>
                Back up now
              </Button>
            ) : (
              <Button size="sm" onClick={() => openSettings('backup')}>
                {data.folder === '' ? 'Choose a backup folder' : 'Open backup settings'}
              </Button>
            )}
          </div>
          {start.isError && (
            <p className={styles.text} role="alert">
              {errorText(start.error)}
            </p>
          )}
          {folderProblem ? <p className={styles.text}>{folderProblem}</p> : data.last_failure && <p className={styles.text}>{data.last_failure.error}</p>}
        </section>
      )}
      <p className="visually-hidden" role="status">
        {message}
      </p>
    </>
  )
}

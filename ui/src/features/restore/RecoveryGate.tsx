import { useState, type ReactNode } from 'react'
import { useHealth, useRestore } from '../../api/queries'
import type { RestoreItem } from '../../api/types'
import { Button } from '../../components/Button'
import { ErrorState, Loading } from '../../components/States'
import { ChooseFolder } from '../settings/ChooseFolder'
import { PendingRestore } from './PendingRestore'
import styles from './Restore.module.css'
import { RestoreDialog } from './RestoreDialog'
import { RestoreList } from './RestoreList'

/** Shows the app, or a way to get the meetings back when the service could not open the database. */
export function RecoveryGate({ children }: { children: ReactNode }) {
  const health = useHealth()
  return health.data?.status === 'recovery' ? <RecoveryScreen /> : children
}

const TITLES = {
  damaged: 'Your meetings could not be opened',
  missing: 'Your meetings are not where they should be',
  newer: 'Your meetings need a newer AfterWords',
}
const TEXTS = {
  damaged:
    'The file that holds your meetings is damaged. Nothing was deleted. Restore the newest copy to go on; if it does not work, try the one after it.',
  missing: 'The file that holds your meetings is gone or empty. Restore the newest copy to go on.',
  newer:
    'A newer version, such as a test version, changed the file that holds your meetings, and this version cannot open it. Nothing was deleted. To go on with everything, install the newer version again. To stay on this version, restore a copy from before; what you added after it is then no longer in the app.',
}

function RecoveryScreen() {
  const [folder, setFolder] = useState('')
  const [choice, setChoice] = useState<RestoreItem | 'empty' | null>(null)
  const status = useRestore(folder)
  const data = status.data
  if (status.isPending) return <Loading label="Looking for backups" />
  if (!data) return <ErrorState error={status.error} onRetry={() => void status.refetch()} />
  const reason = data.reason ?? 'damaged'
  const usable = data.items.some((i) => !i.problem)
  if (data.running && !choice) {
    return (
      <main className={styles.screen}>
        <div className={styles.card}>
          <h1 className={styles.title}>{TITLES[reason]}</h1>
          <PendingRestore running={data.running} folder={folder} />
        </div>
      </main>
    )
  }
  return (
    <main className={styles.screen}>
      <div className={styles.card}>
        <h1 className={styles.title}>{TITLES[reason]}</h1>
        <p>{TEXTS[reason]}</p>
        {data.last_failure && (
          <p className={styles.error} role="alert">
            The last restore did not work. {data.last_failure.error}
          </p>
        )}
        <h2 className={styles.subTitle}>Copies of your meetings</h2>
        {data.items.length > 0 && <RestoreList items={data.items} onChoose={setChoice} />}
        {!usable && <p className={styles.muted}>No usable copy was found yet.</p>}
        {data.folder_problem && (
          <p className={styles.muted}>
            {data.folder}: {data.folder_problem}
          </p>
        )}
        <p className={styles.muted}>Backups you made can be in another folder or on another drive.</p>
        <div className={styles.actions}>
          <ChooseFolder start={data.folder} onPick={setFolder} />
          {/* The newer version can still open them. */}
          {reason !== 'newer' && (
            <Button variant="ghost" onClick={() => setChoice('empty')}>
              Start without meetings
            </Button>
          )}
        </div>
      </div>
      {choice && <RestoreDialog choice={choice} folder={folder} broken={reason} onClose={() => setChoice(null)} />}
    </main>
  )
}

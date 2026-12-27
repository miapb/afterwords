import { useState } from 'react'
import { errorText } from '../../api/errors'
import { useRestore } from '../../api/queries'
import type { RestoreItem } from '../../api/types'
import { Button } from '../../components/Button'
import { lastRestoreText } from '../../lib/restore'
import { PendingRestore } from '../restore/PendingRestore'
import { RestoreDialog } from '../restore/RestoreDialog'
import { RestoreList } from '../restore/RestoreList'
import { ChooseFolder } from './ChooseFolder'
import styles from './SettingsPage.module.css'

/** Under Backup: what can be restored, and the undo of the last restore. */
export function RestoreSettings({ disabled }: { disabled: boolean }) {
  // Empty is the backup folder; another one can be looked in without changing where backups go.
  const [folder, setFolder] = useState('')
  const [choice, setChoice] = useState<RestoreItem | null>(null)
  const status = useRestore(folder)
  const data = status.data
  const last = data?.last
  const undo = last?.undo_id ? data?.items.find((i) => i.id === last.undo_id) : undefined

  return (
    <>
      <h3 className={styles.subTitle}>Restore</h3>
      <p className={styles.hint}>
        Go back to an earlier copy of your meetings. What you have now is kept for 30 days, so you can undo it.
      </p>
      {status.isError && (
        <p className={styles.error} role="alert">
          {errorText(status.error)}
        </p>
      )}
      {last && (
        <dl className={styles.backupFacts}>
          <dt>Last restore</dt>
          <dd>{lastRestoreText(last)}</dd>
        </dl>
      )}
      {last?.delete_rule_off && last.undo_id && (
        <p className={styles.hint}>
          The rule that deletes old meetings was turned off, so that it does not delete them again. You can turn it on
          in Old meetings.
        </p>
      )}
      {last?.now_sent_to && (
        <p className={styles.hint}>
          This restore also changed where new summaries go: {last.now_sent_to}. You can choose another service in
          Engines.
        </p>
      )}
      {undo && (
        <div className={styles.formActions}>
          <Button disabled={disabled} onClick={() => setChoice(undo)}>
            Undo the restore
          </Button>
        </div>
      )}
      {data?.last_failure && !choice && <p className={styles.error}>{data.last_failure.error}</p>}
      {data?.running && !choice ? (
        <PendingRestore running={data.running} folder={folder} />
      ) : (
        data && (
          <>
            {data.items.length > 0 ? (
              <RestoreList items={data.items} disabled={disabled} onChoose={setChoice} />
            ) : (
              !data.running && <p className={styles.hint}>There is nothing to restore yet.</p>
            )}
            {folder !== '' && !data.items.some((i) => i.kind === 'full') && (
              <p className={styles.hint}>{data.folder_problem ?? `No backups were found in ${folder}.`}</p>
            )}
            <div className={styles.formActions}>
              <ChooseFolder label="Look in another folder" start={data.folder} onPick={setFolder} />
            </div>
          </>
        )
      )}
      {choice && <RestoreDialog choice={choice} folder={folder} onClose={() => setChoice(null)} />}
    </>
  )
}

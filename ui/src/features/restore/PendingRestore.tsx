import { useState } from 'react'
import { useCancelRestore } from '../../api/queries'
import type { RestoreRunning } from '../../api/types'
import { Button } from '../../components/Button'
import { canRestartService, restartToRestore } from '../../shell/shell'
import styles from './Restore.module.css'
import { saveNotes } from './saveNotes'

/** A restore whose dialog was closed: finish it or cancel it. */
export function PendingRestore({ running, folder }: { running: RestoreRunning; folder: string }) {
  const cancel = useCancelRestore(folder)
  const [problem, setProblem] = useState<string | null>(null)
  const [unsaved, setUnsaved] = useState(false)
  const ready = running.phase === 'ready'

  const finish = async () => {
    setProblem(null)
    if (!unsaved && !(await saveNotes())) {
      setUnsaved(true)
      return
    }
    await restartToRestore().catch((error: unknown) => setProblem(String(error)))
  }

  return (
    <div className={styles.dialog}>
      <p>
        {!ready
          ? 'A restore is running.'
          : canRestartService()
            ? 'A restore is ready to finish.'
            : 'A restore is ready. Start the service again to finish it.'}
      </p>
      {unsaved && (
        <p className={styles.error} role="alert">
          Some of your text could not be saved. If you restore now, the unsaved changes are lost.
        </p>
      )}
      {problem && (
        <p className={styles.error} role="alert">
          {problem}
        </p>
      )}
      <div className={styles.actions}>
        {ready && canRestartService() && (
          <Button onClick={() => void finish()}>{unsaved ? 'Restore anyway' : 'Finish the restore'}</Button>
        )}
        <Button variant="ghost" onClick={() => cancel.mutate(undefined)}>
          Cancel the restore
        </Button>
      </div>
    </div>
  )
}

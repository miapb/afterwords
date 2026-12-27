import { useCallback, useEffect, useRef, useState } from 'react'
import { errorText } from '../../api/errors'
import { useCancelRestore, useRestore, useStartEmpty, useStartRestore } from '../../api/queries'
import type { RestoreItem, RestoreStatus } from '../../api/types'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { ProgressBar } from '../../components/ProgressBar'
import { confirmText, restoringText, whenText } from '../../lib/restore'
import { canRestartService, restartToRestore } from '../../shell/shell'
import styles from './Restore.module.css'
import { saveNotes } from './saveNotes'

interface Props {
  /** What to restore; 'empty' starts without meetings. */
  choice: RestoreItem | 'empty'
  /** The folder the item was found in. */
  folder: string
  /** Why the database cannot be opened, if so: there is nothing to save first and nothing to undo. */
  broken?: NonNullable<RestoreStatus['reason']>
  onClose: () => void
}

/** Asks, shows how far the restore is, and starts the service again with the restored data. */
export function RestoreDialog({ choice, folder, broken, onClose }: Props) {
  const status = useRestore(folder)
  const start = useStartRestore(folder)
  const startEmpty = useStartEmpty(folder)
  const cancel = useCancelRestore(folder)
  const [started, setStarted] = useState(false)
  const [preparing, setPreparing] = useState(false)
  const [unsaved, setUnsaved] = useState(false)
  const [restartError, setRestartError] = useState<string | null>(null)

  const running = started ? (status.data?.running ?? null) : null
  const ready = running?.phase === 'ready'
  // The answer to the start already says that it runs, so without a run it has ended.
  const failure = started && !running && !cancel.isPending ? (status.data?.last_failure?.error ?? 'The restore ended.') : null
  const startError = start.error ?? startEmpty.error

  const begin = async (anyway: boolean) => {
    if (preparing) return
    setPreparing(true)
    const saved = await saveNotes()
    if (!saved && !anyway) {
      setUnsaved(true)
      setPreparing(false)
      return
    }
    const options = { onSuccess: () => setStarted(true), onSettled: () => setPreparing(false) }
    if (choice === 'empty') startEmpty.mutate(undefined, options)
    else start.mutate(choice.id, options)
  }

  const restart = useCallback(() => {
    setRestartError(null)
    restartToRestore().catch((error: unknown) => setRestartError(String(error)))
  }, [])
  const restarted = useRef(false)
  useEffect(() => {
    if (!ready || restarted.current || !canRestartService()) return
    restarted.current = true
    restart()
  }, [ready, restart])

  const close = () => {
    if (running && !ready) cancel.mutate(undefined)
    onClose()
  }

  const title =
    choice === 'empty' ? 'Start without meetings?' : `Restore ${whenText(choice.created_at)}?`
  const kept =
    broken === undefined
      ? 'What you have now is kept for 30 days, so you can undo this.'
      : broken === 'newer'
        ? 'What you had in the newer version is kept for 30 days. To go back to it, install that version again and choose Undo the restore.'
        : 'What is left of the damaged data is kept for 30 days.'

  return (
    <Dialog
      open
      title={title}
      onClose={close}
      // Closing cancels a restore that is on its way.
      closeOutside={!preparing && !running}
      actions={
        ready ? (
          restartError && (
            <Button variant="primary" onClick={restart}>
              Try again
            </Button>
          )
        ) : failure ? (
          <Button onClick={close}>Close</Button>
        ) : (
          <>
            <Button variant="ghost" onClick={close}>
              Cancel
            </Button>
            {!running && (
              <Button variant={unsaved ? 'danger' : 'primary'} aria-disabled={preparing} onClick={() => void begin(unsaved)}>
                {unsaved ? 'Restore anyway' : choice === 'empty' ? 'Start without meetings' : 'Restore'}
              </Button>
            )}
          </>
        )
      }
    >
      <div className={styles.dialog}>
        {running ? (
          <>
            <ProgressBar value={running.progress} label="Restore progress" working={running.phase !== 'copying'} />
            <p role="status">
              {ready && !canRestartService()
                ? 'Everything is ready. Start the service again to finish.'
                : restoringText(running)}
            </p>
            {restartError && (
              <p className={styles.error} role="alert">
                {restartError}
              </p>
            )}
          </>
        ) : failure ? (
          <p className={styles.error} role="alert">
            {failure}
          </p>
        ) : (
          <>
            <p>{choice === 'empty' ? 'AfterWords starts empty, with your settings.' : confirmText(choice)}</p>
            <p>{kept} AfterWords reloads at the end.</p>
            {unsaved && (
              <p className={styles.error} role="alert">
                Some of your text could not be saved. If you restore now, the unsaved changes are lost.
              </p>
            )}
            {startError && (
              <p className={styles.error} role="alert">
                {errorText(startError)}
              </p>
            )}
          </>
        )}
      </div>
    </Dialog>
  )
}

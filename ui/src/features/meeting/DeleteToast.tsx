import { useEffect, useRef } from 'react'
import { errorText } from '../../api/errors'
import { Button } from '../../components/Button'
import { usePendingDeletes, usePendingDeletesState } from './pendingDeletesContext'
import styles from './DeleteToast.module.css'

interface Props {
  onUndone: (meetingIds: number[]) => void
  /** Where focus goes when the toast hides while it has focus. */
  focusAfter: () => void
}

/** Says meetings were deleted and offers Undo while the deletes wait; says so when one failed. */
export function DeleteToast({ onUndone, focusAfter }: Props) {
  const deletes = usePendingDeletes()
  const { pending, failure } = usePendingDeletesState()
  const waiting = pending.filter((p) => !p.sending)
  const latestId = waiting.at(-1)?.id
  const shown = waiting.length > 0 || failure != null
  const ref = useRef<HTMLDivElement>(null)
  const hasFocus = useRef(false)
  const focusAfterRef = useRef(focusAfter)
  useEffect(() => {
    focusAfterRef.current = focusAfter
  })

  // The page that had focus is gone; the toast takes it so Tab reaches Undo next.
  useEffect(() => {
    if (latestId != null) ref.current?.focus()
  }, [latestId])

  // Hidden by Undo, Dismiss or the timer: focus must not stay on a node that is gone.
  useEffect(() => {
    if (shown || !hasFocus.current) return
    hasFocus.current = false
    focusAfterRef.current()
  }, [shown])

  // One live region throughout, so its changes are read out.
  return (
    <div
      ref={ref}
      className={shown ? styles.toast : 'visually-hidden'}
      role="status"
      tabIndex={-1}
      onFocus={() => (hasFocus.current = true)}
      onBlur={(e) => {
        // A blur from a button being removed is not focus leaving.
        if (e.relatedTarget == null && !document.body.contains(e.target)) return
        if (!e.currentTarget.contains(e.relatedTarget)) hasFocus.current = false
      }}
    >
      {waiting.length > 0 ? (
        <>
          <span className={styles.text}>
            {waiting.length === 1 ? `“${waiting[0]?.title ?? ''}” deleted.` : `${waiting.length} meetings deleted.`}
          </span>
          {/* Only this button stops the clock: the message takes the focus by itself, also after a click. */}
          <Button
            size="sm"
            variant="accent"
            onFocus={() => deletes.hold()}
            onBlur={() => deletes.release()}
            onClick={() => onUndone(deletes.undoAll())}
          >
            Undo
          </Button>
        </>
      ) : failure ? (
        <>
          <span className={styles.text}>
            “{failure.title}” could not be deleted: {errorText(failure.error)}
          </span>
          <Button size="sm" variant="ghost" onClick={() => deletes.dismissFailure()}>
            Dismiss
          </Button>
        </>
      ) : null}
    </div>
  )
}

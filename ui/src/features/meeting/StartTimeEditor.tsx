import { useRef, useState, type SubmitEvent } from 'react'
import { Button } from '../../components/Button'
import { fromLocalInputValue, toLocalInputValue, toOffsetIso } from '../../lib/dates'
import { formatDateTime } from '../../lib/format'
import { cx } from '../../lib/cx'
import { useFocusBack } from '../../lib/useFocusBack'
import controls from '../../styles/controls.module.css'
import styles from './MeetingPane.module.css'

interface Props {
  startedAt: string
  onSave: (startedAt: string) => Promise<unknown>
}

export function StartTimeEditor({ startedAt, onSave }: Props) {
  const [draft, setDraft] = useState<string | null>(null)
  const form = useRef<HTMLFormElement>(null)
  const { button, closing } = useFocusBack(draft != null, form)
  const started = new Date(startedAt)
  const close = () => {
    closing()
    setDraft(null)
  }

  if (draft == null) {
    return (
      <button
        ref={button}
        type="button"
        className={cx(styles.metaButton, controls.target)}
        onClick={() => setDraft(toLocalInputValue(started))}
        title="Change the start time"
      >
        <span className="num">{formatDateTime(started)}</span>
      </button>
    )
  }

  const parsed = fromLocalInputValue(draft)
  const submit = (event: SubmitEvent) => {
    event.preventDefault()
    if (!parsed) return
    close()
    // The input has no seconds, so compare in its own format: an unchanged save must not drop them.
    if (draft !== toLocalInputValue(started)) void onSave(toOffsetIso(parsed)).catch(() => undefined)
  }

  return (
    <form ref={form} className={styles.timeForm} onSubmit={submit}>
      <input
        type="datetime-local"
        aria-label="Start time"
        className={controls.input}
        value={draft}
        autoFocus
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') close()
        }}
      />
      <Button size="sm" variant="ghost" onClick={close}>
        Cancel
      </Button>
      <Button size="sm" type="submit" variant="primary" disabled={!parsed}>
        Save
      </Button>
    </form>
  )
}

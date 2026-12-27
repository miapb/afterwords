import { useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react'
import { errorText } from '../../api/errors'
import { cx } from '../../lib/cx'
import { useFocusBack } from '../../lib/useFocusBack'
import styles from './MeetingPane.module.css'

interface Props {
  title: string
  /** The meeting's, so that a screen reader says the title in its own language. */
  language: string | null
  onSave: (title: string) => Promise<unknown>
}

/**
 * The title is plain text until clicked; Enter saves, Escape goes back. A failed save keeps the text. What the person
 * typed is saved also when it says the same as before: a title of their own is never written again by the app. A field
 * that was only opened is not, as the app can have written a new title meanwhile.
 */
export function TitleEditor({ title, language, onSave }: Props) {
  const [draft, setDraft] = useState<string | null>(null)
  const [typed, setTyped] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [saving, setSaving] = useState(false)
  const ref = useRef<HTMLTextAreaElement>(null)
  const { button, closing } = useFocusBack(draft != null, ref)

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${el.scrollHeight}px`
  }, [draft])

  const cancel = () => {
    closing()
    setDraft(null)
    setTyped(false)
    setError(null)
  }

  const commit = () => {
    if (draft == null || saving) return
    const next = draft.replace(/\s+/g, ' ').trim()
    if (!next) {
      cancel()
      return
    }
    setTyped(true)
    setSaving(true)
    onSave(next).then(
      () => {
        setSaving(false)
        cancel()
      },
      (e: unknown) => {
        setSaving(false)
        setError(e)
      },
    )
  }

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Enter') {
      event.preventDefault()
      commit()
    } else if (event.key === 'Escape') {
      event.preventDefault()
      cancel()
    }
  }

  if (draft == null) {
    return (
      <h1 id="meeting-title" className={styles.title}>
        <button ref={button} type="button" className={styles.titleButton} onClick={() => setDraft(title)} title="Edit the title">
          <span lang={language ?? undefined}>{title}</span>
        </button>
      </h1>
    )
  }
  return (
    <div className={styles.titleEdit}>
      <textarea
        ref={ref}
        id="meeting-title"
        aria-label="Title"
        aria-invalid={error != null}
        aria-describedby={error != null ? 'meeting-title-error' : undefined}
        className={cx(styles.title, styles.titleInput)}
        value={draft}
        maxLength={300}
        rows={1}
        autoFocus
        readOnly={saving}
        onFocus={(e) => e.currentTarget.select()}
        onChange={(e) => {
          setDraft(e.target.value)
          setTyped(true)
          setError(null)
        }}
        onKeyDown={onKeyDown}
        onBlur={() => (typed ? commit() : cancel())}
      />
      {error != null && (
        <p id="meeting-title-error" className={styles.error} role="alert">
          Title not saved: {errorText(error)} Press Enter to try again or Escape to go back.
        </p>
      )}
    </div>
  )
}

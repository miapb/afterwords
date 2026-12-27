import { useEffect, useId, useRef, type MouseEvent, type ReactNode } from 'react'
import { cx } from '../lib/cx'
import styles from './Dialog.module.css'

interface Props {
  open: boolean
  title: string
  onClose: () => void
  children: ReactNode
  actions?: ReactNode
  /** Wide for content that needs the room, such as a picture; reading for longer text. */
  size?: 'wide' | 'reading'
  /**
   * False while a click outside would stop something or lose a change that is not made in a field. Buttons and Escape
   * still close it.
   */
  closeOutside?: boolean
}

/** Whether the pointer is on the dimmed area: it belongs to the dialog element, as its padding does. */
function isOutside(event: MouseEvent<HTMLDialogElement>): boolean {
  if (event.target !== event.currentTarget) return false
  const box = event.currentTarget.getBoundingClientRect()
  return event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom
}

/**
 * A modal on the native <dialog>, which gives focus trapping and Escape for free. A click outside closes it too,
 * unless something was typed or changed in its fields.
 */
export function Dialog({ open, title, onClose, children, actions, size, closeOutside = true }: Props) {
  const ref = useRef<HTMLDialogElement>(null)
  const changed = useRef(false)
  const pressedOutside = useRef(false)
  const titleId = useId()

  useEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    if (open && !dialog.open) {
      changed.current = false
      dialog.showModal()
    }
    if (!open && dialog.open) dialog.close()
  }, [open])

  return (
    <dialog
      ref={ref}
      className={cx(styles.dialog, size && styles[size])}
      onClose={onClose}
      aria-labelledby={titleId}
      onInput={() => {
        changed.current = true
      }}
      onMouseDown={(event) => {
        pressedOutside.current = event.button === 0 && isOutside(event)
      }}
      onClick={(event) => {
        // Both ends of the click: selecting text can start inside and end outside.
        if (pressedOutside.current && isOutside(event) && closeOutside && !changed.current) event.currentTarget.close()
      }}
    >
      <h2 id={titleId} className={styles.title}>
        {title}
      </h2>
      <div className={styles.body}>{children}</div>
      {actions && <div className={styles.actions}>{actions}</div>}
    </dialog>
  )
}

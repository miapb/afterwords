import { useEffect, useId, useRef, type ReactNode } from 'react'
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
}

/** A modal on the native <dialog>, which gives focus trapping and Escape for free. */
export function Dialog({ open, title, onClose, children, actions, size }: Props) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()

  useEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    if (open && !dialog.open) dialog.showModal()
    if (!open && dialog.open) dialog.close()
  }, [open])

  return (
    <dialog ref={ref} className={cx(styles.dialog, size && styles[size])} onClose={onClose} aria-labelledby={titleId}>
      <h2 id={titleId} className={styles.title}>
        {title}
      </h2>
      <div className={styles.body}>{children}</div>
      {actions && <div className={styles.actions}>{actions}</div>}
    </dialog>
  )
}

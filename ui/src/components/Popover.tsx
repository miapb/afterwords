import { useEffect, useRef, type ReactNode, type RefObject } from 'react'
import { cx } from '../lib/cx'
import styles from './Floating.module.css'
import { useOutsideClose } from './useOutsideClose'

interface Props {
  label: string
  /** The element the popover belongs to; a click inside it does not close the popover. */
  anchor: RefObject<HTMLElement | null>
  /** Gets focus back when Escape closes the popover. */
  trigger: RefObject<HTMLElement | null>
  /** Only closes it: the focus may be on its way to something else. */
  onClose: () => void
  align?: 'start' | 'end'
  className?: string
  children: ReactNode
}

/**
 * A small non-modal dialog under its trigger. Focus starts on the element marked data-autofocus, and the dialog
 * closes when the focus goes on to the page, which it would otherwise cover. A field marked data-unsaved keeps it open.
 */
export function Popover({ label, anchor, trigger, onClose, align = 'start', className, children }: Props) {
  const ref = useRef<HTMLDivElement>(null)
  useOutsideClose(true, anchor, () => {
    // A field removed while it has the focus never says it was left, so what was typed would be lost.
    const field = document.activeElement
    if (field instanceof HTMLElement && ref.current?.contains(field)) field.blur()
    onClose()
  })

  useEffect(() => {
    const first =
      ref.current?.querySelector<HTMLElement>('[data-autofocus]') ??
      ref.current?.querySelector<HTMLElement>('input, button, textarea, select')
    first?.focus()
  }, [])

  const onCloseRef = useRef(onClose)
  useEffect(() => {
    onCloseRef.current = onClose
  })
  useEffect(() => {
    // After the field that was left has saved: focusin comes when every focusout is done.
    const onFocusIn = (event: FocusEvent) => {
      if (!(event.target instanceof Node) || anchor.current?.contains(event.target)) return
      // What was typed and is not saved yet would go with the box, so then it stays.
      if (!ref.current?.querySelector('[data-unsaved]')) onCloseRef.current()
    }
    // With the focus on the trigger, or on nothing because what had it is gone. Before the page around it hears
    // the key, which may have an Escape of its own; a confirm dialog that lies over the box closes first.
    const onKeyDown = (event: KeyboardEvent) => {
      const at = document.activeElement
      const near = at === document.body || (anchor.current?.contains(at) && !ref.current?.contains(at))
      // An open menu closes itself.
      if (event.key !== 'Escape' || !near || at?.closest('[role="menu"]') || document.querySelector('dialog[open]')) return
      event.preventDefault()
      event.stopPropagation()
      onCloseRef.current()
      trigger.current?.focus()
    }
    document.addEventListener('focusin', onFocusIn)
    document.addEventListener('keydown', onKeyDown, true)
    return () => {
      document.removeEventListener('focusin', onFocusIn)
      document.removeEventListener('keydown', onKeyDown, true)
    }
  }, [anchor, trigger])

  return (
    <div
      ref={ref}
      role="dialog"
      aria-label={label}
      className={cx(styles.surface, align === 'end' && styles.end, className)}
      onKeyDown={(event) => {
        // A confirm dialog opened from inside closes on its own Escape, not the popover too.
        const inner = (event.target as Element).closest('dialog')
        if (event.key === 'Escape' && !(inner && ref.current?.contains(inner))) {
          event.preventDefault()
          event.stopPropagation()
          onClose()
          trigger.current?.focus()
        }
      }}
    >
      {children}
    </div>
  )
}

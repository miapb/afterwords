import { Fragment, useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from 'react'
import { cx } from '../lib/cx'
import styles from './Floating.module.css'
import { Icon } from './Icon'
import { useOutsideClose } from './useOutsideClose'

export interface MenuItem {
  key: string
  label: ReactNode
  hint?: ReactNode
  /** Set for a choice: the item is a radio and shows a check when true. */
  checked?: boolean
  disabled?: boolean
  danger?: boolean
  /** Neighbouring items with the same group stand under it as their heading. */
  group?: string
  onSelect: () => void
}

interface Props {
  /** Content of the trigger button. */
  button: ReactNode
  /** Name of the trigger, when its content is only an icon or does not say what it opens. */
  buttonLabel?: string
  buttonClassName?: string
  buttonId?: string
  /** For a trigger that fills its row. */
  className?: string
  /** Name of the menu itself. */
  label: string
  items: readonly MenuItem[]
  align?: 'start' | 'end'
  triggerRef?: RefObject<HTMLButtonElement | null>
  /** Called when the menu opens, to close what else the trigger opened. */
  onOpen?: () => void
}

interface Run {
  group: string | undefined
  items: MenuItem[]
}

/** Items in order, split where the group changes; a menu without groups is one run. */
function runs(items: readonly MenuItem[]): Run[] {
  const out: Run[] = []
  for (const item of items) {
    const last = out.at(-1)
    if (last && last.group === item.group) last.items.push(item)
    else out.push({ group: item.group, items: [item] })
  }
  return out
}

/** A menu button: arrow keys move, Enter picks, Escape closes and gives focus back to the button. */
export function Menu({ button, buttonLabel, buttonClassName, buttonId, className, label, items, align = 'start', triggerRef, onOpen }: Props) {
  const [open, setOpenState] = useState(false)
  const setOpen = (to: boolean) => {
    if (to) onOpen?.()
    setOpenState(to)
  }
  const root = useRef<HTMLDivElement>(null)
  const ownTrigger = useRef<HTMLButtonElement>(null)
  const trigger = triggerRef ?? ownTrigger
  const list = useRef<HTMLDivElement>(null)
  const menuId = useId()

  useOutsideClose(open, root, () => setOpen(false))

  useEffect(() => {
    if (!open) return
    const entries = [...(list.current?.querySelectorAll<HTMLElement>('[role^="menuitem"]') ?? [])]
    // A menu of choices opens on the chosen one; a menu of actions that also holds a choice opens at the top.
    const chosen = entries[0]?.getAttribute('role') === 'menuitemradio' ? entries.find((el) => el.getAttribute('aria-checked') === 'true') : undefined
    const start = chosen ?? entries[0]
    start?.focus()
  }, [open])

  // An item that goes away while it has the focus would leave the menu open with no way to close it by keyboard.
  useEffect(() => {
    if (open && document.activeElement === document.body) list.current?.querySelector<HTMLElement>('[role^="menuitem"]')?.focus()
  }, [open, items])

  const close = (returnFocus: boolean) => {
    setOpen(false)
    if (returnFocus) trigger.current?.focus()
  }

  const onKeyDown = (event: KeyboardEvent) => {
    const entries = [...(list.current?.querySelectorAll<HTMLElement>('[role^="menuitem"]') ?? [])]
    const index = entries.findIndex((el) => el === document.activeElement)
    const next =
      event.key === 'ArrowDown' ? (index + 1) % entries.length
      : event.key === 'ArrowUp' ? (index - 1 + entries.length) % entries.length
      : event.key === 'Home' ? 0
      : event.key === 'End' ? entries.length - 1
      : null
    if (next != null) {
      event.preventDefault()
      entries[next]?.focus()
    } else if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      close(true)
    } else if (event.key === 'Tab') {
      close(false)
    }
  }

  return (
    <div className={cx(styles.anchor, className)} ref={root}>
      <button
        ref={trigger}
        id={buttonId}
        type="button"
        className={cx(buttonClassName, 'press')}
        aria-label={buttonLabel}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen(!open)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' && !open) {
            e.preventDefault()
            setOpen(true)
          }
        }}
      >
        {button}
      </button>
      {open && (
        <div
          ref={list}
          id={menuId}
          role="menu"
          aria-label={label}
          className={cx(styles.surface, styles.menu, align === 'end' && styles.end)}
          onKeyDown={onKeyDown}
        >
          {runs(items).map((run, index) => {
            const buttons = run.items.map((item) => (
              <button
                key={item.key}
                type="button"
                role={item.checked === undefined ? 'menuitem' : 'menuitemradio'}
                aria-checked={item.checked}
                aria-disabled={item.disabled ? true : undefined}
                tabIndex={-1}
                className={cx(styles.item, item.danger && styles.danger)}
                onClick={() => {
                  if (item.disabled) return
                  close(true)
                  item.onSelect()
                }}
              >
                {item.checked !== undefined && <span className={styles.mark}>{item.checked && <Icon name="check" size={14} />}</span>}
                <span className={styles.itemText}>
                  <span>
                    {item.danger && (
                      <span className={styles.dangerIcon}>
                        <Icon name="trash" size={14} />
                      </span>
                    )}
                    {item.label}
                  </span>
                  {item.hint && <span className={styles.hint}>{item.hint}</span>}
                </span>
              </button>
            ))
            return (
              <Fragment key={run.items[0]?.key}>
                {index > 0 && <div className={styles.rule} role="separator" />}
                {run.group ? (
                  <div role="group" aria-label={run.group}>
                    <div className={styles.groupLabel} aria-hidden="true">
                      {run.group}
                    </div>
                    {buttons}
                  </div>
                ) : (
                  buttons
                )}
              </Fragment>
            )
          })}
        </div>
      )}
    </div>
  )
}

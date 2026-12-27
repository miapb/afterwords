import { useId, useState, type InputHTMLAttributes } from 'react'
import type { PersonChoice } from '../lib/actionItems'
import { cx } from '../lib/cx'
import styles from './NameCombobox.module.css'

type InputProps = Omit<InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange' | 'onSelect' | 'list' | 'role'>

interface Props extends InputProps {
  value: string
  /** The people to pick from. Those from other meetings are listed only once something is typed; any
   * other name can be typed too. */
  people: readonly PersonChoice[]
  /** Whether value was typed since the field opened, so only the names that hold it are listed. */
  typed: boolean
  onType: (value: string) => void
  onPick: (name: string) => void
  /** Escape with the list closed already. */
  onCancel?: () => void
  wrapperClassName?: string
}

/** A text field with a list of names under it. The browser's own list hides every name but the current one. */
export function NameCombobox({ value, people, typed, onType, onPick, onCancel, wrapperClassName, ...input }: Props) {
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const listId = useId()
  const wanted = value.trim().toLocaleLowerCase()
  const searching = typed && wanted !== ''
  const shown = people.filter((p) => (searching ? p.name.toLocaleLowerCase().includes(wanted) : !p.from))
  const listed = open && shown.length > 0
  const hinted = open && !searching && people.some((p) => p.from)
  const current = listed ? shown[active] : undefined

  const show = () => {
    setOpen(true)
    setActive(-1)
  }
  const pick = (name: string) => {
    setOpen(false)
    onPick(name)
  }
  const move = (step: number) => {
    if (!listed) show()
    if (shown.length === 0) return
    setActive((at) => {
      const from = listed ? at : -1
      return from === -1 && step < 0 ? shown.length - 1 : (from + step + shown.length) % shown.length
    })
  }

  return (
    <span className={cx(styles.wrapper, wrapperClassName)}>
      <input
        {...input}
        role="combobox"
        aria-expanded={listed}
        aria-controls={listed ? listId : undefined}
        aria-autocomplete="list"
        aria-describedby={hinted ? `${listId}-hint` : input['aria-describedby']}
        aria-activedescendant={current === undefined ? undefined : `${listId}-${String(active)}`}
        autoComplete="off"
        value={value}
        onClick={show}
        onChange={(e) => {
          onType(e.target.value)
          show()
        }}
        onBlur={(e) => {
          setOpen(false)
          input.onBlur?.(e)
        }}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault()
            move(e.key === 'ArrowDown' ? 1 : -1)
          } else if (e.key === 'Enter' && current !== undefined) {
            e.preventDefault()
            pick(current.name)
          } else if (e.key === 'Escape' && (listed || hinted)) {
            e.preventDefault()
            e.stopPropagation()
            setOpen(false)
            onCancel?.()
          } else {
            if (e.key === 'Enter') setOpen(false)
            input.onKeyDown?.(e)
          }
        }}
      />
      {(listed || hinted) && (
        // The field keeps the focus, so leaving it does not save what was typed before the pick.
        <div className={styles.panel} onMouseDown={(e) => e.preventDefault()}>
          {listed && (
            <ul id={listId} role="listbox" aria-label="People" className={styles.list}>
              {shown.map(({ name, from }, i) => (
                <li
                  key={name}
                  id={`${listId}-${String(i)}`}
                  role="option"
                  aria-selected={name.toLocaleLowerCase() === wanted}
                  ref={i === active ? scrollIntoView : undefined}
                  className={cx(styles.option, i === active && styles.active)}
                  onClick={() => pick(name)}
                >
                  {name}
                  {from && <span className={styles.from}> {from}</span>}
                </li>
              ))}
            </ul>
          )}
          {hinted && (
            <p id={`${listId}-hint`} className={styles.hint}>
              Type to find others
            </p>
          )}
        </div>
      )}
    </span>
  )
}

function scrollIntoView(option: HTMLLIElement | null) {
  option?.scrollIntoView({ block: 'nearest' })
}

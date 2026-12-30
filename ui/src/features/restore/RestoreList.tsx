import { useEffect, useRef, useState } from 'react'
import type { RestoreItem } from '../../api/types'
import { Button } from '../../components/Button'
import { itemText, whenText } from '../../lib/restore'
import styles from './Restore.module.css'

const SHOWN = 5

/** What can be restored, newest first. */
export function RestoreList({
  items,
  disabled = false,
  onChoose,
}: {
  items: RestoreItem[]
  disabled?: boolean
  onChoose: (item: RestoreItem) => void
}) {
  const [all, setAll] = useState(false)
  const firstAdded = useRef<HTMLLIElement>(null)
  // The button that showed the rest is gone; the keyboard goes on at the first of them.
  useEffect(() => {
    if (all) firstAdded.current?.focus()
  }, [all])
  const shown = all ? items : items.slice(0, SHOWN)
  return (
    <>
      <ul className={styles.list}>
        {shown.map((item, index) => {
          const when = whenText(item.created_at)
          return (
            <li key={item.id} ref={index === SHOWN ? firstAdded : undefined} tabIndex={index === SHOWN ? -1 : undefined} className={styles.item}>
              <div className={styles.text}>
                <span className={styles.when}>{when}</span>
                <span className={styles.what}>{itemText(item)}</span>
                {item.problem && <span className={styles.what}>{item.problem}</span>}
                {item.problem && item.kind === 'set_aside' && <span className={styles.what}>{item.path}</span>}
              </div>
              {!item.problem && (
                <Button size="sm" disabled={disabled} aria-label={`Restore ${when}`} onClick={() => onChoose(item)}>
                  Restore
                </Button>
              )}
            </li>
          )
        })}
      </ul>
      {items.length > SHOWN && !all && (
        <div>
          <Button size="sm" variant="ghost" onClick={() => setAll(true)}>
            Show all {items.length}
          </Button>
        </div>
      )}
    </>
  )
}

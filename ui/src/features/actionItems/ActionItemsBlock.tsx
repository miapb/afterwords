import { useId, useRef, useState } from 'react'
import { useActionItemActions, useActionItems } from '../../api/queries'
import { Button } from '../../components/Button'
import { ErrorState } from '../../components/States'
import { ownerOf } from '../../lib/actionItems'
import { useToday } from '../../lib/useToday'
import { ActionItemRow, ItemForm } from './ActionItemRow'
import styles from './ActionItems.module.css'
import { useColumnSizing } from './useColumnSizing'
import { usePeopleToPick } from './usePeopleToPick'
import { useTicks } from './useTicks'

interface Props {
  meetingId: number
  hasSummary: boolean
  onOpenLine: (segmentId: number) => void
}

/** The meeting's action items with their ticks, under the summary; items can be added by hand here. */
export function ActionItemsBlock({ meetingId, hasSummary, onOpenLine }: Props) {
  const items = useActionItems({ meeting_id: meetingId })
  const { add, update, remove } = useActionItemActions()
  const ticks = useTicks(String(meetingId))
  const [adding, setAdding] = useState(false)
  const [announcement, setAnnouncement] = useState('')
  const today = useToday()
  const headingId = useId()
  const addButton = useRef<HTMLButtonElement>(null)
  const list = [...(items.data ?? [])].sort((a, b) => a.position - b.position || a.id - b.id)
  const people = usePeopleToPick()(meetingId)
  const sized = useRef<HTMLElement>(null)
  const columns = useColumnSizing(sized, list.map(ownerOf))

  return (
    <section ref={sized} style={columns.style} className={styles.section} aria-labelledby={headingId}>
      <div className={styles.sectionHead}>
        <h2 id={headingId} className={styles.sectionTitle} tabIndex={-1}>
          Action items
        </h2>
      </div>
      {items.isError && <ErrorState title="Action items could not be loaded" error={items.error} onRetry={() => void items.refetch()} />}
      {ticks.error && (
        <p className={styles.error} role="alert">
          {ticks.error}
        </p>
      )}
      {items.data && list.length === 0 && !adding && (
        <p className={styles.sectionEmpty}>
          {hasSummary
            ? 'The summary names no action items. Add one if something was agreed.'
            : 'Action items from the summary show here, and you can add your own.'}
        </p>
      )}
      {list.length > 0 && (
        <div className={styles.columns}>
          <span>Task</span>
          <span className={styles.columnOwner}>
            {columns.handle('owner', 'Owner')}
            Owner
          </span>
          <span className={styles.columnDue}>
            {columns.handle('due', 'Due')}
            Due
          </span>
        </div>
      )}
      {list.length > 0 && (
        <ul className={styles.list}>
          {list.map((item) => (
            <li key={item.id}>
              <ActionItemRow
                item={item}
                done={item.done}
                today={today}
                showMeeting={false}
                people={people}
                onTick={(done) => ticks.tick(item, done)}
                onSave={(patch) => update.mutateAsync({ item, patch })}
                onDelete={() =>
                  remove.mutateAsync(item).then(() => {
                    setAnnouncement('Action item deleted.')
                    window.setTimeout(() => document.getElementById(headingId)?.focus(), 0)
                  })
                }
                focusInstead={() => document.getElementById(headingId)?.focus()}
                onOpenLine={onOpenLine}
              />
            </li>
          ))}
        </ul>
      )}
      {adding ? (
        <ItemForm
          title="Add an action item"
          people={people}
          submitLabel="Add"
          onSave={(body) =>
            add.mutateAsync({ meetingId, body }).then(() => setAnnouncement('Action item added.'))
          }
          onDone={() => {
            setAdding(false)
            window.setTimeout(() => addButton.current?.focus(), 0)
          }}
        />
      ) : (
        <div className={styles.addRow}>
          <Button ref={addButton} size="sm" variant="accent" onClick={() => setAdding(true)}>
            Add action item
          </Button>
        </div>
      )}
      <div className="visually-hidden" role="status">
        {announcement}
      </div>
    </section>
  )
}

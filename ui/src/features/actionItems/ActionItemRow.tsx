import { useId, useRef, useState, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import type { ActionItem, ActionItemCreate, ActionItemPatch } from '../../api/types'
import { meetingsRoute, routeHash } from '../../app/route'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Icon } from '../../components/Icon'
import { Menu, type MenuItem } from '../../components/Menu'
import { NameCombobox } from '../../components/NameCombobox'
import { Popover } from '../../components/Popover'
import { dueHint, formatDay, hintMeaning, isOverdue, ownerOf, setDate, type PersonChoice } from '../../lib/actionItems'
import { cx } from '../../lib/cx'
import { formatDayOf } from '../../lib/format'
import controls from '../../styles/controls.module.css'
import { doubtsOf } from '../../lib/whereSaid'
import bar from '../meeting/MeetingTopBar.module.css'
import { Doubts, SaidPlaces } from '../meeting/WhereSaid'
import styles from './ActionItems.module.css'

export const MAX_TASK_CHARS = 500
export const MAX_FIELD_CHARS = 100

interface RowProps {
  item: ActionItem
  /** Shown as ticked, which differs from the item while a tick waits for the service. */
  done: boolean
  today: Date
  /** The meeting's title and date as a link back, on the page across meetings. */
  showMeeting: boolean
  /** People to pick from when the owner is changed. */
  people: readonly PersonChoice[]
  onTick: (done: boolean) => void
  onSave: (patch: ActionItemPatch) => Promise<unknown>
  /** Starts selecting several, where the list can. */
  onSelect?: () => void
  onDelete: () => Promise<unknown>
  /** Where focus goes when an edit took the item out of the list. */
  focusInstead: () => void
  /** Opens the meeting's transcript at a line. */
  onOpenLine: (segmentId: number) => void
}

const menuId = (id: number) => `action-item-more-${id}`

export function ActionItemRow({ item, done, today, showMeeting, people, onTick, onSave, onSelect, onDelete, focusInstead, onOpenLine }: RowProps) {
  const [editing, setEditing] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const menuButton = useRef<HTMLButtonElement>(null)
  const anchor = useRef<HTMLDivElement>(null)
  const noteId = useId()
  const doubtId = useId()
  // What is done needs no check any more.
  const doubts = done ? [] : doubtsOf('task', item.said)
  const note = item.source === 'manual' ? 'Added by hand' : !item.in_summary ? 'No longer in the summary' : null

  // A new day can move the row to another group, or out of the list: find it where it is now.
  const refocus = () =>
    window.setTimeout(() => {
      const button = document.getElementById(menuId(item.id))
      if (button) button.focus()
      else focusInstead()
    }, 0)

  // Another owner can take the row out of the list, and the keyboard with it.
  const refocusIfGone = () =>
    window.setTimeout(() => {
      if (document.activeElement === document.body && !document.getElementById(menuId(item.id))) focusInstead()
    }, 0)

  const save = (patch: ActionItemPatch) => {
    setProblem(null)
    return onSave(patch).catch((error: unknown) => {
      setProblem(`Not saved: ${errorText(error)}`)
      throw error
    })
  }

  const menu: MenuItem[] = [
    { key: 'edit', label: 'Edit', onSelect: () => setEditing(true) },
    ...(onSelect ? [{ key: 'select', label: 'Select', onSelect }] : []),
    {
      key: 'delete',
      label: 'Delete',
      danger: true,
      onSelect: () => {
        setDeleteError(null)
        setConfirming(true)
      },
    },
  ]

  return (
    <div className={cx(styles.row, done && styles.rowDone)}>
      <input
        type="checkbox"
        id={`action-item-${item.id}`}
        className={cx(controls.check, styles.check)}
        checked={done}
        aria-describedby={[note && noteId, doubts.length > 0 && doubtId].filter(Boolean).join(' ') || undefined}
        onChange={(e) => onTick(e.target.checked)}
      />
      <div className={styles.body}>
        {editing ? (
          <TaskEditor
            task={item.task}
            onSave={(task) => save({ task })}
            onDone={() => {
              setEditing(false)
              refocus()
            }}
          />
        ) : (
          <div>
            <label htmlFor={`action-item-${item.id}`} className={styles.task}>
              <span lang={item.meeting_language ?? undefined}>{item.task}</span>
            </label>
            <SaidPlaces said={item.said} about={item.task} onOpenLine={onOpenLine} />
          </div>
        )}
        <Doubts id={doubtId} doubts={doubts} />
        {note && (
          <span id={noteId} className={styles.note}>
            {note}
          </span>
        )}
        {problem && (
          <span className={styles.error} role="alert">
            {problem}
          </span>
        )}
      </div>
      <div className={styles.fields}>
        <OwnerField item={item} people={people} onSave={(owner) => save({ owner }).then(refocusIfGone)} />
        <DateField item={item} done={done} today={today} onSave={(day) => save({ due_text: day }).then(refocus)} />
        {showMeeting && (
          <a
            className={styles.meetingLink}
            href={routeHash(meetingsRoute(item.meeting_id))}
            title={`${item.meeting_title}, ${meetingDate(item.meeting_started_at, today)}`}
          >
            <span lang={item.meeting_language ?? undefined} className={styles.meetingTitle}>{item.meeting_title}</span>
          </a>
        )}
        {showMeeting && <span className={styles.meetingDay}>{meetingDate(item.meeting_started_at, today)}</span>}
        <div className={floating.anchor} ref={anchor}>
          <Menu
            label={`More for: ${item.task}`}
            button={<Icon name="more" size={16} />}
            buttonLabel={`More: ${item.task}`}
            buttonClassName={styles.moreButton}
            buttonId={menuId(item.id)}
            align="end"
            items={menu}
            triggerRef={menuButton}
          />
          {confirming && (
            <Popover label="Delete this action item?" anchor={anchor} trigger={menuButton} align="end" onClose={() => setConfirming(false)}>
              <div className={bar.confirm}>
                <p className={bar.confirmTitle}>Delete this action item?</p>
                <p className={bar.confirmText}>
                  {item.source === 'summary' && item.in_summary
                    ? 'A new summary can bring it back.'
                    : 'It cannot be brought back.'}
                </p>
                {deleteError && (
                  <p className={styles.error} role="alert">
                    Not deleted: {deleteError}
                  </p>
                )}
                <div className={bar.confirmActions}>
                  <Button
                    size="sm"
                    variant="ghost"
                    data-autofocus
                    onClick={() => {
                      setConfirming(false)
                      menuButton.current?.focus()
                    }}
                  >
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    disabled={deleting}
                    onClick={() => {
                      setDeleting(true)
                      onDelete().then(
                        () => setConfirming(false),
                        (error: unknown) => {
                          setDeleting(false)
                          setDeleteError(errorText(error))
                        },
                      )
                    }}
                  >
                    Delete
                  </Button>
                </div>
              </div>
            </Popover>
          )}
        </div>
      </div>
    </div>
  )
}

/** The task in its own column: Enter or leaving the field saves, Escape puts it back. */
function TaskEditor({ task, onSave, onDone }: { task: string; onSave: (task: string) => Promise<unknown>; onDone: () => void }) {
  const [draft, setDraft] = useState(task)
  const done = useRef(false)
  const finish = () => {
    if (done.current) return
    done.current = true
    const text = draft.trim()
    if (!text || text === task) {
      onDone()
      return
    }
    // A failed save keeps the field open with the typed text; the row says why.
    onSave(text).then(onDone, () => {
      done.current = false
    })
  }
  return (
    <textarea
      className={styles.taskEditor}
      aria-label="Task"
      value={draft}
      maxLength={MAX_TASK_CHARS}
      rows={1}
      autoFocus
      onFocus={(e) => e.currentTarget.select()}
      onChange={(e) => setDraft(e.target.value.replace(/\n/g, ' '))}
      onBlur={finish}
      onKeyDown={(event) => {
        if (event.key === 'Enter') {
          event.preventDefault()
          finish()
        } else if (event.key === 'Escape') {
          event.preventDefault()
          event.stopPropagation()
          done.current = true
          onDone()
        }
      }}
    />
  )
}

/** The person on the row itself: type or pick a name; Enter or leaving the field saves, Escape puts it back. */
function OwnerField({ item, people, onSave }: { item: ActionItem; people: readonly PersonChoice[]; onSave: (owner: string | null) => Promise<unknown> }) {
  const saved = ownerOf(item)
  const [draft, setDraft] = useState<string | null>(null)
  // The name on its way, so that leaving the field does not send it again.
  const sent = useRef<string | null>(null)

  const save = (next: string) => {
    if (next === sent.current) return
    if (next === saved && sent.current === null) {
      setDraft(null)
      return
    }
    setDraft(next)
    sent.current = next
    const answered = () => {
      if (sent.current !== next) return
      sent.current = null
      // Not what was typed since then.
      setDraft((now) => (now === next ? null : now))
    }
    onSave(next || null).then(answered, answered)
  }

  return (
    <NameCombobox
      wrapperClassName={styles.ownerCell}
      className={styles.owner}
      value={draft ?? saved}
      // The field cuts long names off.
      title={saved || undefined}
      people={people}
      typed={draft !== null}
      maxLength={MAX_FIELD_CHARS}
      placeholder="Add person"
      aria-label={`Person for: ${item.task}`}
      onType={setDraft}
      onPick={save}
      onCancel={() => setDraft(null)}
      onBlur={() => {
        if (draft !== null) save(draft.trim())
      }}
      onKeyDown={(e) => {
        if (e.key === 'Enter') {
          if (draft !== null) save(draft.trim())
        } else if (e.key === 'Escape' && draft !== null) {
          e.stopPropagation()
          setDraft(null)
        }
      }}
    />
  )
}

interface DateProps {
  item: ActionItem
  done: boolean
  today: Date
  onSave: (day: string | null) => Promise<unknown>
}

/** The day, chosen in the system's calendar, or what was said in the meeting, such as "next week". */
function DateField({ item, done, today, onSave }: DateProps) {
  const date = setDate(item)
  const hint = dueHint(item)
  const meaning = hintMeaning(item, today)
  const overdue = isOverdue({ ...item, done }, today)

  return (
    <span className={cx(styles.date, !date && styles.dateEmpty)} title={meaning ?? undefined}>
      {overdue && <span className={styles.warmDot} aria-hidden="true" />}
      <span aria-hidden="true">{date ? formatDay(date, today) : (hint ?? 'Set date')}</span>
      <input
        type="date"
        className={styles.dateInput}
        value={date ?? ''}
        aria-label={`Due date for: ${item.task}${overdue ? ' (overdue)' : ''}${meaning ? `. ${meaning}` : ''}`}
        onClick={(e) => openPicker(e.currentTarget)}
        onKeyDown={(e) => {
          if (e.key === 'Tab' || e.key === 'Escape') return
          // The field is invisible: keys that would change the day unseen do nothing.
          e.preventDefault()
          if (e.key === 'Enter' || e.key === ' ') openPicker(e.currentTarget)
        }}
        onChange={(e) => {
          const day = e.target.value
          // Clearing a day that was never set must not wipe what was said in the meeting.
          if (day || date) void onSave(day || null).catch(() => undefined)
        }}
      />
    </span>
  )
}

function openPicker(input: HTMLInputElement) {
  try {
    input.showPicker()
  } catch {
    // No picker here: the day can still be set in the Edit form.
  }
}

const meetingDate = (startedAt: string, today: Date) => formatDayOf(new Date(startedAt), today, { day: 'numeric', month: 'short' })

interface FormProps {
  title: string
  /** People to pick the owner from. */
  people: readonly PersonChoice[]
  submitLabel: string
  onSave: (input: ActionItemCreate) => Promise<unknown>
  onDone: () => void
}

/** A new item's task, owner and day; Escape or Cancel adds nothing. */
export function ItemForm({ title, people, submitLabel, onSave, onDone }: FormProps) {
  const [task, setTask] = useState('')
  const [owner, setOwner] = useState('')
  const [ownerTyped, setOwnerTyped] = useState(false)
  const [due, setDue] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const id = useId()

  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!task.trim()) {
      setProblem('Write the task.')
      document.getElementById(`${id}-task`)?.focus()
      return
    }
    setSaving(true)
    onSave({ task: task.trim(), owner: owner.trim() || null, due_text: due || null }).then(onDone, (error: unknown) => {
      setSaving(false)
      setProblem(`Not saved: ${errorText(error)}`)
    })
  }

  return (
    <form
      className={styles.form}
      aria-label={title}
      onSubmit={submit}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault()
          event.stopPropagation()
          onDone()
        }
      }}
    >
      <div className={styles.formTask}>
        <label htmlFor={`${id}-task`} className={styles.formLabel}>
          Task
        </label>
        <input
          id={`${id}-task`}
          className={controls.input}
          value={task}
          maxLength={MAX_TASK_CHARS}
          autoFocus
          aria-invalid={problem === 'Write the task.' || undefined}
          aria-describedby={problem ? `${id}-problem` : undefined}
          onChange={(e) => setTask(e.target.value)}
        />
      </div>
      <div className={styles.formRow}>
        <div className={styles.formField}>
          <label htmlFor={`${id}-owner`} className={styles.formLabel}>
            Owner
          </label>
          <NameCombobox
            id={`${id}-owner`}
            className={controls.input}
            value={owner}
            people={people}
            typed={ownerTyped}
            maxLength={MAX_FIELD_CHARS}
            onType={(name) => {
              setOwner(name)
              setOwnerTyped(true)
            }}
            onPick={(name) => {
              setOwner(name)
              setOwnerTyped(false)
            }}
          />
        </div>
        <div className={styles.formField}>
          <label htmlFor={`${id}-due`} className={styles.formLabel}>
            Due date
          </label>
          <input id={`${id}-due`} type="date" className={controls.input} value={due} onChange={(e) => setDue(e.target.value)} />
        </div>
      </div>
      {problem && (
        <p id={`${id}-problem`} className={styles.error} role="alert">
          {problem}
        </p>
      )}
      <div className={styles.formActions}>
        <Button size="sm" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button size="sm" variant="primary" type="submit" disabled={saving}>
          {submitLabel}
        </Button>
      </div>
    </form>
  )
}

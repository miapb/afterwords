import { useId, useRef, useState, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useCreateMeeting } from '../../api/queries'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Icon } from '../../components/Icon'
import { Menu } from '../../components/Menu'
import { Popover } from '../../components/Popover'
import { cx } from '../../lib/cx'
import controls from '../../styles/controls.module.css'
import { quickCompares } from '../meeting/quickCompares'
import styles from './NewMeeting.module.css'

const LABEL = 'New meeting without a recording'
const COMPARE_TITLE = 'Notes comparison'

interface Props {
  /** Null while a recording cannot be started from here. */
  onRecord: (() => void) | null
  onImport: () => void
  onCreated: (meetingId: number) => void
  /** A notes-only meeting made to compare notes in: opens on its Compare tab. */
  onCompare: (meetingId: number) => void
}

/** The side menu's main button: a recorded meeting, one that holds notes only, or one from an audio file. */
export function StartMeeting({ onRecord, onImport, onCreated, onCompare }: Props) {
  const [formOpen, setFormOpen] = useState(false)
  const compare = useCreateMeeting()
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  return (
    <div className={cx(floating.anchor, styles.start)} ref={anchor}>
      <Menu
        className={styles.startMenu}
        buttonClassName={styles.startButton}
        triggerRef={trigger}
        label="New meeting"
        button={
          <>
            <Icon name="plus" size={16} />
            <span>New meeting</span>
          </>
        }
        buttonLabel="New meeting"
        items={[
          {
            key: 'record',
            label: 'Record now',
            hint: onRecord ? undefined : 'Not available right now',
            disabled: !onRecord,
            onSelect: () => onRecord?.(),
          },
          { key: 'notes', label: 'Notes only', onSelect: () => setFormOpen(true) },
          { key: 'import', label: 'From an audio file', onSelect: onImport },
          {
            key: 'compare',
            label: 'Compare notes',
            disabled: compare.isPending,
            // Starts at once, like a recording: the title can be changed on the page.
            onSelect: () =>
              compare.mutate(
                { title: COMPARE_TITLE },
                {
                  onSuccess: (meeting) => {
                    quickCompares.add(meeting.id)
                    onCompare(meeting.id)
                  },
                },
              ),
          },
        ]}
      />
      {compare.error && (
        <p className={styles.error} role="alert">
          Not created: {errorText(compare.error)}
        </p>
      )}
      {formOpen && (
        <Popover label={LABEL} anchor={anchor} trigger={trigger} onClose={() => setFormOpen(false)}>
          <NewMeetingForm
            onCancel={() => {
              setFormOpen(false)
              trigger.current?.focus()
            }}
            onCreated={(id) => {
              setFormOpen(false)
              trigger.current?.focus()
              onCreated(id)
            }}
          />
        </Popover>
      )}
    </div>
  )
}

function NewMeetingForm({ onCancel, onCreated }: { onCancel: () => void; onCreated: (meetingId: number) => void }) {
  const create = useCreateMeeting()
  const [title, setTitle] = useState('')
  const [missing, setMissing] = useState(false)
  const id = useId()

  const submit = (event: SubmitEvent) => {
    event.preventDefault()
    const name = title.trim()
    if (!name) {
      setMissing(true)
      return
    }
    create.mutate({ title: name }, { onSuccess: (meeting) => onCreated(meeting.id) })
  }

  return (
    <form className={styles.form} onSubmit={submit}>
      <p className={styles.title}>{LABEL}</p>
      <div className={styles.field}>
        <label htmlFor={`${id}-title`} className={styles.label}>
          Title
        </label>
        <input
          id={`${id}-title`}
          className={controls.input}
          value={title}
          data-unsaved={title.trim() ? '' : undefined}
          maxLength={300}
          data-autofocus
          aria-invalid={missing || undefined}
          aria-describedby={missing ? `${id}-error` : undefined}
          onChange={(e) => {
            setTitle(e.target.value)
            if (e.target.value.trim()) setMissing(false)
          }}
        />
        {missing && (
          <p id={`${id}-error`} className={styles.error}>
            Give the meeting a title.
          </p>
        )}
      </div>
      {create.error && (
        <p className={styles.error} role="alert">
          Not created: {errorText(create.error)}
        </p>
      )}
      <div className={styles.actions}>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button size="sm" type="submit" variant="primary" disabled={create.isPending}>
          {create.isPending ? 'Creating…' : 'Create'}
        </Button>
      </div>
    </form>
  )
}

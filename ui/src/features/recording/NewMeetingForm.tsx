import { useId, useState, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useCreateMeeting } from '../../api/queries'
import { Button } from '../../components/Button'
import controls from '../../styles/controls.module.css'
import styles from './NewMeetingForm.module.css'
import { NEW_MEETING_LABEL } from './newMeetingLabel'

interface Props {
  onCancel: () => void
  onCreated: (meetingId: number) => void
}

/** Makes a meeting that holds notes only: asks for its title. */
export function NewMeetingForm({ onCancel, onCreated }: Props) {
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
      <p className={styles.title}>{NEW_MEETING_LABEL}</p>
      <div className={styles.field}>
        <label htmlFor={`${id}-title`} className={styles.label}>
          Title
        </label>
        <input
          id={`${id}-title`}
          className={controls.input}
          value={title}
          maxLength={300}
          data-autofocus
          // Keeps the small window open while something typed would be lost.
          data-unsaved={title.trim() ? '' : undefined}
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

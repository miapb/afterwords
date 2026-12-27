import { useRef, useState, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useAddSpeaker, useRenameSpeaker } from '../../api/queries'
import type { Meeting, MeetingDetail, MentionedLabel } from '../../api/types'
import floating from '../../components/Floating.module.css'
import { Icon } from '../../components/Icon'
import { Popover } from '../../components/Popover'
import { cx } from '../../lib/cx'
import controls from '../../styles/controls.module.css'
import { nameOf, needsName, speakersInOrder } from '../../lib/speakers'
import { isProcessed, type MeetingState } from '../../lib/status'
import styles from './Participants.module.css'
import { Avatar, PeopleList } from './People'
import { SpeakerLabels } from './SpeakerLabels'

type Speaker = MeetingDetail['speakers'][number]

const SHOWN_AVATARS = 4

interface Props {
  meeting: Meeting
  state: MeetingState
  speakers: readonly Speaker[]
  mentioned?: readonly MentionedLabel[]
}

/** Who was in the meeting: their letters and names on one button, which opens the list to edit and to label the voices. */
export function Participants({ meeting, state, speakers: unsorted, mentioned = [] }: Props) {
  const speakers = speakersInOrder(unsorted)
  const labels = labelsButton(meeting, state)
  const [open, setOpen] = useState(false)
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  // The list waited for its number to be saved while the keyboard went on to the page: now it can close.
  const closeWhenLeft = () => {
    const box = anchor.current
    const at = document.activeElement
    // On nothing is not left: a click on an empty part of the list does that too.
    if (at !== document.body && !box?.contains(at) && !box?.querySelector('[data-unsaved]')) setOpen(false)
  }
  const unnamed = speakers.filter(needsName).length
  const names = speakers.map(nameOf).join(', ')
  const unnamedText = unnamed === 1 ? '1 needs a name' : `${String(unnamed)} need names`

  return (
    <div className={cx(floating.anchor, styles.picker)} ref={anchor}>
      <button
        ref={trigger}
        type="button"
        className={cx(styles.trigger, 'press')}
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-label={speakers.length > 0 ? `Participants: ${names}${unnamed > 0 ? `, ${unnamedText}` : ''}` : 'Add participants'}
        onClick={() => setOpen(!open)}
      >
        {speakers.length > 0 ? (
          <>
            <span className={styles.stack}>
              {speakers.slice(0, SHOWN_AVATARS).map((s) => (
                <Avatar key={s.label} speaker={s} small />
              ))}
              {speakers.length > SHOWN_AVATARS && <span className={styles.more}>+{speakers.length - SHOWN_AVATARS}</span>}
            </span>
            {unnamed > 0 && <span className={styles.unnamed}>{unnamedText}</span>}
          </>
        ) : (
          <>
            <Icon name="plus" size={12} />
            <span className={styles.names}>Add</span>
          </>
        )}
        <Icon name="chevron" size={12} />
      </button>
      {labels && !open && (
        <button type="button" className={cx(styles.labels, 'press')} aria-haspopup="dialog" onClick={() => setOpen(true)}>
          {labels}
        </button>
      )}
      {open && (
        <Popover label="Participants" anchor={anchor} trigger={trigger} onClose={() => setOpen(false)} className={styles.panel}>
          <div className={styles.panelHead}>
            <span className={styles.panelTitle} tabIndex={-1} data-autofocus>
              Participants
            </span>
          </div>
          <People meetingId={meeting.id} speakers={speakers} />
          <AddPerson meetingId={meeting.id} />
          <MentionedLabels meetingId={meeting.id} speakers={speakers} mentioned={mentioned} />
          {meeting.recorded && (
            <div className={styles.voices}>
              <SpeakerLabels meeting={meeting} state={state} onSaved={closeWhenLeft} />
            </div>
          )}
        </Popover>
      )}
    </div>
  )
}

/** Said beside the participants while labelling is still a choice; once done it is only in the list. */
function labelsButton(meeting: Meeting, state: MeetingState): string | null {
  if (!meeting.recorded) return null
  if (meeting.label_speakers_editable) return meeting.label_speakers ? 'Speaker labels on' : 'Label speakers'
  return isProcessed(state) && meeting.has_audio && meeting.labels_state !== 'done' ? 'Label speakers' : null
}

/** The list keeps its order while it is open, or a name that was just typed would move under the keyboard. */
function People({ meetingId, speakers }: { meetingId: number; speakers: readonly Speaker[] }) {
  const [order, setOrder] = useState(() => speakers.map((s) => s.label))
  const arrived = speakers.filter((s) => !order.includes(s.label))
  if (arrived.length > 0) setOrder([...order, ...arrived.map((s) => s.label)])
  const kept = [...speakers].sort((a, b) => order.indexOf(a.label) - order.indexOf(b.label))
  return kept.length > 0 ? <PeopleList meetingId={meetingId} speakers={kept} /> : null
}

/** Labels the summary or action items still have for a voice that is gone, each with a choice of who it was. */
function MentionedLabels({ meetingId, speakers, mentioned }: { meetingId: number; speakers: readonly Speaker[]; mentioned: readonly MentionedLabel[] }) {
  const identify = useRenameSpeaker(meetingId)
  // One answered while the list is open stays, so a wrong pick can be put right.
  const [asked] = useState(() => new Set(mentioned.filter((m) => !m.name).map((m) => m.label)))
  const shown = mentioned.filter((m) => !m.name || asked.has(m.label))
  const people = speakers.filter((s) => s.label !== 'others').map(nameOf)
  if (shown.length === 0 || people.length === 0) return null
  return (
    <div className={styles.mentioned}>
      <p className={styles.mentionedText}>Still named in the summary or action items, but no longer in the list. Who was it?</p>
      <ul className={styles.mentionedList}>
        {shown.map(({ label, name }) => (
          <li key={label} className={styles.mentionedRow}>
            <span>{label}</span>
            <select
              className={cx(controls.select, styles.mentionedSelect)}
              aria-label={`Who was ${label}?`}
              value={name ?? ''}
              disabled={identify.isPending}
              onChange={(e) => identify.mutate({ label, displayName: e.target.value })}
            >
              {!name && <option value="">Choose</option>}
              {people.map((person) => (
                <option key={person} value={person}>
                  {person}
                </option>
              ))}
            </select>
          </li>
        ))}
      </ul>
      {identify.isError && (
        <p className={styles.error} role="alert">
          {errorText(identify.error)}
        </p>
      )}
    </div>
  )
}

function AddPerson({ meetingId }: { meetingId: number }) {
  const add = useAddSpeaker(meetingId)
  const [name, setName] = useState('')
  const submit = (event: SubmitEvent) => {
    event.preventDefault()
    if (name.trim() && !add.isPending) add.mutate(name.trim(), { onSuccess: () => setName('') })
  }
  return (
    <form className={styles.add} onSubmit={submit}>
      <span className={styles.addIcon} aria-hidden="true">
        <Icon name="plus" size={14} />
      </span>
      <input
        className={styles.addInput}
        aria-label="Add a participant"
        placeholder="Add a participant"
        value={name}
        data-unsaved={name.trim() ? '' : undefined}
        maxLength={100}
        // Not disabled, which would drop the focus before the next name.
        readOnly={add.isPending}
        onChange={(e) => setName(e.target.value)}
      />
      {add.isError && (
        <p className={styles.error} role="alert">
          {errorText(add.error)}
        </p>
      )}
    </form>
  )
}

import { useEffect, useRef, useState, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useAddSpeaker, useChooseInvited, useRenameSpeaker } from '../../api/queries'
import type { Meeting, MeetingDetail, MentionedLabel } from '../../api/types'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Icon } from '../../components/Icon'
import { Popover } from '../../components/Popover'
import { cx } from '../../lib/cx'
import { isPhone } from '../../lib/system'
import controls from '../../styles/controls.module.css'
import { nameOf, needsName, speakersInOrder } from '../../lib/speakers'
import { isProcessed, type MeetingState } from '../../lib/status'
import styles from './Participants.module.css'
import { Avatar, PeopleList } from './People'
import { SpeakerLabels } from './SpeakerLabels'

type Speaker = MeetingDetail['speakers'][number]

const SHOWN_AVATARS = 4
const SHOWN_INVITED = 12

interface Props {
  meeting: Meeting
  state: MeetingState
  speakers: readonly Speaker[]
  mentioned?: readonly MentionedLabel[]
  /** Names from the calendar that nobody in the meeting has yet. */
  invited?: readonly string[]
}

/** Who was in the meeting: their letters and names on one button, which opens the list to edit and to label the voices. */
export function Participants({ meeting, state, speakers: unsorted, mentioned = [], invited = [] }: Props) {
  const speakers = speakersInOrder(unsorted)
  const labels = labelsButton(meeting, state)
  const [open, setOpen] = useState(false)
  const [pointed, setPointed] = useState<string | null>(null)
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  // The list waited for its number to be saved while the keyboard went on to the page: now it can close.
  const closeWhenLeft = () => {
    const box = anchor.current
    const at = document.activeElement
    // On nothing is not left: a click on an empty part of the list does that too.
    if (at !== document.body && !box?.contains(at) && !box?.querySelector('[data-unsaved]')) setOpen(false)
  }
  const waiting = speakers.filter(needsName)
  const unnamed = waiting.length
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
          <People meetingId={meeting.id} speakers={speakers} onPoint={setPointed} />
          <AddPerson meetingId={meeting.id} />
          <Invited meetingId={meeting.id} names={invited} speaker={waiting.find((s) => s.label === pointed) ?? waiting[0]} />
          <MentionedLabels meetingId={meeting.id} speakers={speakers} mentioned={mentioned} />
          {meeting.recorded && !isPhone() && (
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
  // The phone doesn't tell voices apart yet.
  if (!meeting.recorded || isPhone()) return null
  if (meeting.label_speakers_editable) return meeting.label_speakers ? 'Speaker labels on' : 'Label speakers'
  return isProcessed(state) && meeting.has_audio && meeting.labels_state !== 'done' ? 'Label speakers' : null
}

/** The list keeps its order while it is open, or a name that was just typed would move under the keyboard. */
function People({ meetingId, speakers, onPoint }: { meetingId: number; speakers: readonly Speaker[]; onPoint: (label: string) => void }) {
  const [order, setOrder] = useState(() => speakers.map((s) => s.label))
  const arrived = speakers.filter((s) => !order.includes(s.label))
  if (arrived.length > 0) setOrder([...order, ...arrived.map((s) => s.label)])
  const kept = [...speakers].sort((a, b) => order.indexOf(a.label) - order.indexOf(b.label))
  return kept.length > 0 ? <PeopleList meetingId={meetingId} speakers={kept} onPoint={onPoint} /> : null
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

/** Who the calendar says was invited. A name does nothing until it is pressed: then the speaker without a name has it. */
function Invited({ meetingId, names, speaker }: { meetingId: number; names: readonly string[]; speaker: Speaker | undefined }) {
  const choose = useChooseInvited(meetingId)
  const [all, setAll] = useState(false)
  // Whom the text named when the button went down. The page can change before the click.
  const meant = useRef<string | null>(null)
  const list = useRef<HTMLUListElement>(null)
  const before = useRef(names)
  useEffect(() => {
    const gone = before.current.findIndex((name) => !names.includes(name))
    before.current = names
    if (gone < 0 || document.activeElement !== document.body) return
    // The keyboard was on the name that was chosen, so it goes on to the next one.
    const left = list.current?.querySelectorAll('button') ?? []
    left[Math.min(gone, left.length - 1)]?.focus()
  }, [names])
  useEffect(() => {
    // The button that showed them all is gone.
    if (all && document.activeElement === document.body) list.current?.querySelectorAll('button').item(SHOWN_INVITED).focus()
  }, [all])
  if (names.length === 0) return null
  const label = speaker?.label ?? null
  const shown = all ? names : names.slice(0, SHOWN_INVITED)
  return (
    <div className={styles.invited}>
      <p className={styles.mentionedText}>Invited, from your calendar. Press a name to {speaker ? `use it for ${speaker.label}` : 'add it'}.</p>
      <ul ref={list} className={styles.invitedList} aria-label="Invited">
        {shown.map((name) => (
          <li key={name}>
            <Button
              size="sm"
              className={styles.invitedName}
              title={name}
              busy={choose.isPending}
              onPointerDown={() => (meant.current = label)}
              // A key held down would go on with the next names.
              onKeyDown={(event) => event.repeat && event.preventDefault()}
              onClick={(event) => {
                // The second click of a double click would land on the name that has moved there. Zero is the keyboard.
                if (event.detail < 2) choose.mutate({ label: event.detail === 0 ? label : meant.current, name })
              }}
            >
              <span>{name}</span>
            </Button>
          </li>
        ))}
        {shown.length < names.length && (
          <li>
            <Button size="sm" variant="ghost" onClick={() => setAll(true)}>
              Show all {names.length}
            </Button>
          </li>
        )}
      </ul>
      {choose.error && (
        <p className={styles.error} role="alert">
          {errorText(choose.error)}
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

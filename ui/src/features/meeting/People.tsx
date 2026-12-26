import { useId, useState, type CSSProperties } from 'react'
import { errorText } from '../../api/errors'
import { useMeeting, usePlaySpeakerClip, useRemoveSpeaker, useRenameSpeaker, useSetOwnSpeaker } from '../../api/queries'
import { stopClip } from '../../lib/playClip'
import type { MeetingDetail } from '../../api/types'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { Icon } from '../../components/Icon'
import { cx } from '../../lib/cx'
import { personColor } from '../../lib/personColor'
import { canBeOwn, isRemovable, nameOf, needsName } from '../../lib/speakers'
import controls from '../../styles/controls.module.css'
import styles from './People.module.css'
import { RemoveSpeakerDialog } from './TranscriptDrawer'

type Speaker = MeetingDetail['speakers'][number]

export function Avatar({ speaker, small }: { speaker: Speaker; small?: boolean }) {
  const name = nameOf(speaker)
  const unnamed = needsName(speaker)
  const color = speaker.is_me ? 'var(--accent)' : unnamed ? undefined : personColor(name)
  return (
    <span className={cx(styles.avatar, small && styles.small, unnamed && styles.unnamedAvatar)} style={{ '--avatar': color } as CSSProperties} data-letter={unnamed ? '?' : (name.trim()[0] ?? '?').toUpperCase()} aria-hidden="true" />
  )
}

/** Everyone in the meeting, each name edited where it stands and saved on leaving the field. */
export function PeopleList({ meetingId, speakers }: { meetingId: number; speakers: readonly Speaker[] }) {
  return (
    <ul className={styles.list} aria-label="Participants">
      {speakers.map((speaker) => (
        <li key={speaker.label}>
          <Person meetingId={meetingId} speaker={speaker} />
        </li>
      ))}
    </ul>
  )
}

function Person({ meetingId, speaker }: { meetingId: number; speaker: Speaker }) {
  const rename = useRenameSpeaker(meetingId)
  const remove = useRemoveSpeaker(meetingId)
  const play = usePlaySpeakerClip(meetingId)
  const hasAudio = useMeeting(meetingId).data?.meeting.has_audio ?? false
  const [removing, setRemoving] = useState(false)
  const [claiming, setClaiming] = useState(false)
  const name = nameOf(speaker)
  const problem = rename.error ?? remove.error ?? play.error

  return (
    <div className={styles.row}>
      <Avatar speaker={speaker} />
      <NameField
        speaker={speaker}
        saving={rename.isPending}
        onSave={(displayName, onError) => rename.mutate({ label: speaker.label, displayName }, { onError })}
      />
      {speaker.display_name && !speaker.added && <span className={styles.label}>{speaker.label}</span>}
      <span className={styles.actions}>
        {hasAudio && !speaker.added && (
          <button
            type="button"
            className={cx(styles.action, 'press')}
            onClick={() => (play.isPending ? stopClip() : play.mutate(speaker.label))}
            aria-label={play.isPending ? `Stop the clip of ${name}` : `Play a clip of ${name}`}
            title={play.isPending ? 'Stop' : 'Play a clip'}
          >
            <Icon name={play.isPending ? 'stop' : 'play'} size={14} />
          </button>
        )}
        {canBeOwn(speaker) && (
          <button
            type="button"
            className={cx(styles.own, 'press')}
            onClick={() => setClaiming(true)}
            aria-label={`${name} is me`}
          >
            This is me
          </button>
        )}
        {isRemovable(speaker) && (
          <button
            type="button"
            className={cx(styles.action, 'press')}
            disabled={remove.isPending}
            // Someone added by hand has no lines to lose, so there is nothing to confirm.
            onClick={() => (speaker.added ? remove.mutate(speaker.label) : setRemoving(true))}
            aria-label={`Remove ${name}`}
            title="Remove"
          >
            <Icon name="close" size={14} />
          </button>
        )}
      </span>
      {problem && (
        <span className={styles.error} role="alert">
          {errorText(problem)}
        </span>
      )}
      {removing && <RemoveSpeakerDialog meetingId={meetingId} speaker={speaker} onClose={() => setRemoving(false)} />}
      {claiming && <OwnVoiceDialog meetingId={meetingId} speaker={speaker} onClose={() => setClaiming(false)} />}
    </div>
  )
}

/** Asks which mistake labelling made, as the two are put right in different ways. */
function OwnVoiceDialog({ meetingId, speaker, onClose }: { meetingId: number; speaker: Speaker; onClose: () => void }) {
  const own = useSetOwnSpeaker(meetingId)
  const [swap, setSwap] = useState(false)
  const id = useId()
  const choices = [
    {
      swap: false,
      label: 'Add it to my lines',
      hint: 'You were heard as two people. The lines of both become yours, and this one leaves the list.',
    },
    {
      swap: true,
      label: 'Swap it with my lines',
      hint: 'Someone else was taken for you. What stands as your lines goes to a new speaker. Redo the summary afterwards, so that it has the right person too.',
    },
  ]
  return (
    <Dialog
      open
      title={`Is “${nameOf(speaker)}” you?`}
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" disabled={own.isPending} onClick={() => own.mutate({ label: speaker.label, swap }, { onSuccess: onClose })}>
            {own.isPending ? 'Saving…' : 'This is me'}
          </Button>
        </>
      }
    >
      <fieldset className={styles.choices}>
        <legend className="visually-hidden">What to do with the lines</legend>
        {choices.map((choice) => (
          <div key={choice.label} className={styles.choice}>
            {/* The hint stays outside the label, so it is the radio's description, not part of its name. */}
            <label className={styles.choiceLabel}>
              <input
                type="radio"
                className={controls.radio}
                name={id}
                checked={swap === choice.swap}
                aria-describedby={`${id}-${String(choice.swap)}`}
                onChange={() => setSwap(choice.swap)}
              />
              {choice.label}
            </label>
            <span id={`${id}-${String(choice.swap)}`} className={styles.choiceHint}>
              {choice.hint}
            </span>
          </div>
        ))}
      </fieldset>
      {own.error && (
        <p className={styles.error} role="alert">
          {errorText(own.error)}
        </p>
      )}
    </Dialog>
  )
}

interface NameFieldProps {
  speaker: Speaker
  saving: boolean
  onSave: (displayName: string | null, onError: () => void) => void
}

function NameField({ speaker, saving, onSave }: NameFieldProps) {
  const name = nameOf(speaker)
  const [draft, setDraft] = useState(name)
  const [typing, setTyping] = useState(false)
  const [listed, setListed] = useState(name)
  // The name on its way to the service. The page gets the new list a moment after it is saved.
  const [sent, setSent] = useState<{ displayName: string | null } | null>(null)
  const saved = sent ? sent.displayName : (speaker.display_name ?? null)
  // A rename from elsewhere shows here, but does not take away what is being typed. While a name is on its way,
  // the list is one from before it.
  if (listed !== name) {
    setListed(name)
    if (!saving) {
      setSent(null)
      if (!typing) setDraft(name)
    }
  }
  const save = () => {
    setTyping(false)
    const value = draft.trim()
    // Emptied, or back to the detected label: the label is used again.
    const isLabel = speaker.is_me ? value.toLowerCase() === speaker.label : value === speaker.label
    const displayName = value && !isLabel ? value : null
    setDraft(displayName ?? speaker.label)
    if (displayName === saved) return
    setSent({ displayName })
    onSave(displayName, () => setSent(null))
  }
  return (
    <input
      className={cx(styles.name, speaker.is_me && styles.me)}
      aria-label={`Name of ${speaker.label}`}
      value={draft}
      maxLength={100}
      spellCheck={false}
      onChange={(e) => {
        setTyping(true)
        setDraft(e.target.value)
      }}
      onBlur={save}
      onKeyDown={(e) => {
        if (e.key === 'Enter') e.currentTarget.blur()
        const before = saved ?? speaker.label
        if (e.key === 'Escape' && draft !== before) {
          // Undoes the typing first; the next Escape closes the panel or drawer.
          e.preventDefault()
          e.stopPropagation()
          setTyping(false)
          setDraft(before)
        }
      }}
    />
  )
}

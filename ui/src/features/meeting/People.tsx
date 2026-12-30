import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { errorText } from '../../api/errors'
import { useClearOwnSpeaker, useMeeting, usePlaySpeakerClip, useRemoveSpeaker, useRenameSpeaker, useSetOwnSpeaker } from '../../api/queries'
import { stopClip } from '../../lib/playClip'
import type { MeetingDetail } from '../../api/types'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { Icon } from '../../components/Icon'
import { cx } from '../../lib/cx'
import { personColor } from '../../lib/personColor'
import { canBeOwn, isRemovable, nameOf, needsName } from '../../lib/speakers'
import styles from './People.module.css'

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
export function PeopleList({ meetingId, speakers, onPoint }: { meetingId: number; speakers: readonly Speaker[]; onPoint?: (label: string) => void }) {
  const list = useRef<HTMLUListElement>(null)
  const shown = useRef(speakers)
  useEffect(() => {
    const gone = shown.current.findIndex((before) => !speakers.some((s) => s.label === before.label))
    shown.current = speakers
    if (gone < 0 || document.activeElement !== document.body) return
    // The keyboard was on someone who is no longer in the list, so it goes on to who is there now.
    const names = list.current?.querySelectorAll('input') ?? []
    names[Math.min(gone, names.length - 1)]?.focus()
  }, [speakers])
  return (
    <ul ref={list} className={styles.list} aria-label="Participants">
      {speakers.map((speaker) => (
        // Their field or one of their buttons: this is the one the user is busy with.
        <li key={speaker.label} onFocus={() => onPoint?.(speaker.label)}>
          <Person meetingId={meetingId} speaker={speaker} othersOnMic={speakers.some(canBeOwn)} />
        </li>
      ))}
    </ul>
  )
}

function Person({ meetingId, speaker, othersOnMic }: { meetingId: number; speaker: Speaker; othersOnMic: boolean }) {
  const rename = useRenameSpeaker(meetingId)
  const remove = useRemoveSpeaker(meetingId)
  const own = useSetOwnSpeaker(meetingId)
  const notOwn = useClearOwnSpeaker(meetingId)
  const play = usePlaySpeakerClip(meetingId)
  const hasAudio = useMeeting(meetingId).data?.meeting.has_audio ?? false
  const [removing, setRemoving] = useState(false)
  const name = nameOf(speaker)
  // The user stays in the list when their lines turned out to be someone else's.
  const hasLines = !speaker.added && (!speaker.is_me || speaker.on_mic)
  const problem = rename.error ?? remove.error ?? own.error ?? notOwn.error ?? play.error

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
        {hasAudio && hasLines && (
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
            // Not disabled while it is saved, which would drop the focus.
            aria-disabled={own.isPending || undefined}
            onClick={() => !own.isPending && own.mutate(speaker.label)}
            aria-label={`${name} is me`}
            title="Adds these lines to yours"
          >
            This is me
          </button>
        )}
        {speaker.is_me && speaker.on_mic && othersOnMic && (
          <button
            type="button"
            className={cx(styles.notOwn, 'press')}
            aria-disabled={notOwn.isPending || undefined}
            onClick={() => !notOwn.isPending && notOwn.mutate()}
            title="Someone else was taken for you: these lines go to a new speaker. Redo the summary to correct it too."
          >
            Not me
          </button>
        )}
        {isRemovable(speaker) && (
          <button
            type="button"
            className={cx(styles.action, 'press')}
            aria-disabled={remove.isPending || undefined}
            // Someone added by hand has no lines to lose, so there is nothing to confirm.
            onClick={() => {
              if (!speaker.added) setRemoving(true)
              else if (!remove.isPending) remove.mutate(speaker.label)
            }}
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
      {isRemovable(speaker) && <RemoveSpeakerDialog open={removing} meetingId={meetingId} speaker={speaker} onClose={() => setRemoving(false)} />}
    </div>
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
      // The field cuts long names off when there is no room.
      title={name}
      maxLength={100}
      spellCheck={false}
      onChange={(e) => {
        setTyping(true)
        setDraft(e.target.value)
      }}
      onBlur={save}
      onKeyDown={(e) => {
        // Saved with the keyboard still in the field, so it keeps its place in the list.
        if (e.key === 'Enter') save()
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

/** Asks first: the lines of a removed speaker go back to "others". */
function RemoveSpeakerDialog({ open, meetingId, speaker, onClose }: { open: boolean; meetingId: number; speaker: Speaker; onClose: () => void }) {
  const remove = useRemoveSpeaker(meetingId)
  return (
    <Dialog
      open={open}
      title={`Remove “${speaker.display_name ?? speaker.label}”?`}
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose} autoFocus>
            Cancel
          </Button>
          <Button variant="danger" disabled={remove.isPending} onClick={() => remove.mutate(speaker.label, { onSuccess: onClose })}>
            {remove.isPending ? 'Removing…' : 'Remove'}
          </Button>
        </>
      }
    >
      <p>Their lines go back to “others”. The summary stays as it is.</p>
      {remove.error && (
        <p className={styles.error} role="alert">
          {errorText(remove.error)}
        </p>
      )}
    </Dialog>
  )
}

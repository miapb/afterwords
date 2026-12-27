import { useEffect, useId, useRef, useState } from 'react'
import { errorText } from '../../api/errors'
import { useAddSpeakerLabels, useRemoveSpeakerLabels, useSpeakersStatus, useUpdateMeeting } from '../../api/queries'
import type { Meeting } from '../../api/types'
import { Button } from '../../components/Button'
import { Checkbox } from '../../components/Checkbox'
import { Dialog } from '../../components/Dialog'
import { cx } from '../../lib/cx'
import { formatDateTime } from '../../lib/format'
import { speakerDownloadNote } from '../../lib/speakers'
import { isProcessed, type MeetingState } from '../../lib/status'
import controls from '../../styles/controls.module.css'
import styles from './SpeakerLabels.module.css'

const MAX_OTHER_VOICES = 30

const asText = (count: number | null | undefined) => (count == null ? '' : String(count))
/** Empty lets labelling find the number: null. */
const asCount = (text: string) => (text.trim() === '' ? null : Number(text))
const isCount = (count: number | null, min: number) =>
  count == null || (Number.isInteger(count) && count >= min && count <= MAX_OTHER_VOICES)

interface VoicesFieldProps {
  label: string
  min: number
  value: string
  /** Keeps the participants open, where a number that is not saved would go unseen. */
  unsaved?: boolean
  onChange: (value: string) => void
  onBlur?: () => void
}

function VoicesField({ label, min, value, unsaved, onChange, onBlur }: VoicesFieldProps) {
  const id = useId()
  return (
    <div className={styles.voices}>
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="number"
        className={`${controls.input} ${styles.voicesInput}`}
        min={min}
        max={MAX_OTHER_VOICES}
        step={1}
        placeholder="Auto"
        aria-invalid={isCount(asCount(value), min) ? undefined : true}
        value={value}
        data-unsaved={unsaved ? '' : undefined}
        onChange={(e) => onChange(e.target.value)}
        onBlur={onBlur}
      />
    </div>
  )
}

const ROOM_LABEL = 'People in the room besides you'

/** Asked before labelling, as the voices at one microphone are hard to count without help. */
function RoomVoices({ meeting, onSave, onSaved }: { meeting: Meeting; onSave: (count: number | null) => void; onSaved: () => void }) {
  const [text, setText] = useState(asText(meeting.room_voices))
  const count = asCount(text)
  const unsaved = count !== (meeting.room_voices ?? null)
  const wasUnsaved = useRef(false)
  useEffect(() => {
    if (wasUnsaved.current && !unsaved) onSaved()
    wasUnsaved.current = unsaved
  }, [unsaved, onSaved])
  return (
    <VoicesField
      label={ROOM_LABEL}
      min={0}
      value={text}
      unsaved={unsaved}
      onChange={setText}
      onBlur={() => {
        if (isCount(count, 0) && unsaved) onSave(count)
      }}
    />
  )
}

/**
 * The meeting's speaker-label switch. Before processing labels it is a checkbox; after, labels are
 * added (while the audio is kept) or removed as their own actions. `onSaved` is called when the number
 * of people in the room is saved.
 */
export function SpeakerLabels({ meeting, state, onSaved }: { meeting: Meeting; state: MeetingState; onSaved: () => void }) {
  const update = useUpdateMeeting(meeting.id)
  const status = useSpeakersStatus()
  const setupNote =
    status.data && !status.data.usable
      ? `Not set up yet: ${status.data.reason ?? 'see Settings.'}`
      : speakerDownloadNote(status.data)

  if (meeting.label_speakers_editable) {
    return (
      <div className={styles.block}>
        <Checkbox
          label="Label speakers"
          checked={meeting.label_speakers}
          disabled={update.isPending}
          onChange={(label_speakers) => update.mutate({ label_speakers })}
          hint={meeting.label_speakers ? setupNote : null}
        />
        {meeting.label_speakers && (
          <RoomVoices meeting={meeting} onSave={(room_voices) => update.mutate({ room_voices })} onSaved={onSaved} />
        )}
        {update.error && (
          <p className={styles.error} role="alert">
            Not saved: {errorText(update.error)}
          </p>
        )}
      </div>
    )
  }

  const processed = isProcessed(state)
  const labelled = meeting.labels_state === 'done'
  return (
    <div className={cx(styles.block, labelled && styles.line)}>
      <p className={styles.state}>{stateText(meeting)}</p>
      {meeting.labels_reason && meeting.labels_state !== 'done' && (
        <p className={styles.reason}>{meeting.labels_reason}</p>
      )}
      {processed && (
        <div className={styles.actions}>
          {meeting.has_audio ? (
            <AddLabels meeting={meeting} again={labelled} setupNote={setupNote} />
          ) : (
            !labelled && <p className={styles.reason}>Labels can no longer be added: the audio was deleted.</p>
          )}
          {labelled && <RemoveLabels meeting={meeting} />}
        </div>
      )}
    </div>
  )
}

function stateText(meeting: Meeting): string {
  switch (meeting.labels_state) {
    case 'done':
      return 'Speakers labelled'
    case 'skipped':
      return 'Speaker labels skipped'
    case 'failed':
      return 'Speaker labels failed'
    default:
      return meeting.label_speakers ? 'Speaker labels on' : 'No speaker labels'
  }
}

function AddLabels({ meeting, again, setupNote }: { meeting: Meeting; again: boolean; setupNote: string | null }) {
  const [open, setOpen] = useState(false)
  const [withSummary, setWithSummary] = useState(true)
  const [voices, setVoices] = useState(asText(meeting.other_voices))
  const [room, setRoom] = useState(asText(meeting.room_voices))
  const otherVoices = asCount(voices)
  const roomVoices = asCount(room)
  const countOk = isCount(otherVoices, 1) && isCount(roomVoices, 0)
  const add = useAddSpeakerLabels(meeting.id)
  const until = meeting.audio_delete_after ? formatDateTime(new Date(meeting.audio_delete_after)) : null
  return (
    <>
      <Button
        size="sm"
        variant="accent"
        onClick={() => {
          setVoices(asText(meeting.other_voices))
          setRoom(asText(meeting.room_voices))
          setOpen(true)
        }}
      >
        {again ? 'Label speakers again' : 'Add speaker labels'}
      </Button>
      <Dialog
        open={open}
        title={again ? 'Label the speakers again?' : 'Add speaker labels?'}
        onClose={() => setOpen(false)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
            <Button
              variant="primary"
              disabled={add.isPending || !countOk}
              onClick={() => add.mutate({ withSummary, otherVoices, roomVoices }, { onSuccess: () => setOpen(false) })}
            >
              {add.isPending ? 'Queuing…' : again ? 'Label again' : 'Add labels'}
            </Button>
          </>
        }
      >
        <p>
          The recording is split by voice on this PC, both the call and your microphone. It takes a while and can mix people up when they talk over
          each other.{again ? ' Names you gave stay with the same voice. Voices you made one can become separate again.' : ''}
        </p>
        {until && <p className={styles.reason}>The audio is kept until {until}; after that labels can no longer be added.</p>}
        <VoicesField label={ROOM_LABEL} min={0} value={room} onChange={setRoom} />
        <VoicesField label="People in the call besides you" min={1} value={voices} onChange={setVoices} />
        <p className={styles.reason}>
          Leave a number empty to have it found out. Give it when someone was missed or added, or when there were more than eight.
        </p>
        <Checkbox
          label="Also write the summary again, with the names"
          checked={withSummary}
          onChange={setWithSummary}
          hint="The current summary is kept as an earlier version. A title that the app wrote is written again too."
        />
        {setupNote && <p className={styles.reason}>{setupNote}</p>}
        {add.error && (
          <p className={styles.error} role="alert">
            {errorText(add.error)}
          </p>
        )}
      </Dialog>
    </>
  )
}

function RemoveLabels({ meeting }: { meeting: Meeting }) {
  const [open, setOpen] = useState(false)
  const remove = useRemoveSpeakerLabels(meeting.id)
  return (
    <>
      <Button size="sm" variant="ghost" onClick={() => setOpen(true)}>
        Remove labels
      </Button>
      <Dialog
        open={open}
        title="Remove the speaker labels?"
        onClose={() => setOpen(false)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
            <Button
              variant="danger"
              disabled={remove.isPending}
              onClick={() => remove.mutate(undefined, { onSuccess: () => setOpen(false) })}
            >
              {remove.isPending ? 'Removing…' : 'Remove labels'}
            </Button>
          </>
        }
      >
        <p>
          The call’s lines go back to “others” and your microphone’s to you, and the names you gave those speakers are lost. The summary
          stays as it is.
          {meeting.has_audio ? '' : ' The audio is deleted, so the labels cannot be added again.'}
        </p>
        {remove.error && (
          <p className={styles.error} role="alert">
            {errorText(remove.error)}
          </p>
        )}
      </Dialog>
    </>
  )
}

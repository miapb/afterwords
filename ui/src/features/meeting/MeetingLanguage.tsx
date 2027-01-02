import { use, useEffect, useId, useRef, useState } from 'react'
import { errorText } from '../../api/errors'
import { useEngines, useSettings, useSoundInBackups, useTranscribeAgain, useTranscriptLanguages } from '../../api/queries'
import type { EngineStatus, Meeting } from '../../api/types'
import { ENGINES_SECTION_ID, OpenSettingsContext } from '../../app/openSettings'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { formatSize } from '../../lib/backup'
import { cx } from '../../lib/cx'
import { cloudNotice, findEngine, WHERE_UNCHECKED, whereUnchecked } from '../../lib/engines'
import { formatDateTime } from '../../lib/format'
import { soundTo } from '../../lib/speechService'
import controls from '../../styles/controls.module.css'
import { ChooseFolder } from '../settings/ChooseFolder'
import styles from './MeetingLanguage.module.css'
import page from './MeetingPane.module.css'
import { MEETING_STATE_ID } from './transcriptToggle'

/** The language of a processed meeting, by name. A wrong one is changed from here. */
export function MeetingLanguage({ meeting, name }: { meeting: Meeting; name: string }) {
  const [open, setOpen] = useState(false)
  const started = useRef(false)
  // The button goes while the meeting is written again, and the focus with it: that goes to what is said there.
  useEffect(
    () => () => {
      if (started.current) document.getElementById(MEETING_STATE_ID)?.focus()
    },
    [],
  )
  return (
    <>
      <button
        type="button"
        className={cx(page.metaButton, controls.target)}
        onClick={() => setOpen(true)}
        title="Change the language"
      >
        {name}
      </button>
      <LanguageDialog
        meeting={meeting}
        name={name}
        open={open}
        onClose={() => setOpen(false)}
        onStarted={() => {
          started.current = true
        }}
      />
    </>
  )
}

interface Props {
  meeting: Meeting
  /** The language the meeting is written in now. */
  name: string
  open: boolean
  onClose: () => void
  onStarted?: () => void
}

/** Transcribes the meeting again in the language the person picks. Without its recording that needs a backup
    that still has it. */
export function LanguageDialog({ meeting, name, open, onClose, onStarted }: Props) {
  const [picked, setPicked] = useState('')
  // Empty is the backup folder; another one can be looked in without changing where backups go.
  const [folder, setFolder] = useState('')
  const inBackups = useSoundInBackups(meeting.id, folder, open && !meeting.has_audio)
  const again = useTranscribeAgain(meeting.id)
  const backup = meeting.has_audio ? undefined : inBackups.data
  const possible = meeting.has_audio || backup?.found != null
  const close = () => {
    setPicked('')
    setFolder('')
    again.reset()
    onClose()
  }
  const start = () =>
    again.mutate({ language: picked, backupFolder: backup?.folder ?? null }, {
      onSuccess: () => {
        onStarted?.()
        close()
      },
    })
  return (
    <Dialog
      open={open}
      title="Change the language"
      onClose={close}
      actions={
        <>
          {/* One button, so that it keeps the focus when a backup is found. */}
          <Button variant={possible ? 'ghost' : 'secondary'} onClick={close}>
            {possible ? 'Cancel' : 'Close'}
          </Button>
          {possible && (
            <Button variant="primary" disabled={picked === '' || again.isPending} onClick={start}>
              {again.isPending ? 'Starting…' : 'Transcribe again'}
            </Button>
          )}
        </>
      }
    >
      <p>
        This meeting was written in {name}.{' '}
        {meeting.has_audio
          ? 'Choose the language that was spoken to have it transcribed again.'
          : `To write it in another language, AfterWords needs the recording, and that was deleted${goneOn(meeting)}.`}
      </p>
      {!meeting.has_audio && <InBackups lookup={inBackups} picked={folder} onPick={setFolder} />}
      {possible && (
        <>
          <LanguageSelect meeting={meeting} open={open} value={picked} onChange={setPicked} />
          <WhatHappens meeting={meeting} onLeave={close} />
        </>
      )}
      {again.error && (
        <p className={styles.error} role="alert">
          Not started: {errorText(again.error)}
        </p>
      )}
    </Dialog>
  )
}

const goneOn = (meeting: Meeting) =>
  meeting.audio_deleted_at ? ` on ${formatDateTime(new Date(meeting.audio_deleted_at))}` : ''

interface InBackupsProps {
  lookup: ReturnType<typeof useSoundInBackups>
  /** The folder the person chose; empty while it is the backup folder. */
  picked: string
  onPick: (folder: string) => void
}

/** Whether a backup still has the recording, and what else can be done when none has. */
function InBackups({ lookup, picked, onPick }: InBackupsProps) {
  const { data, error } = lookup
  const found = data?.found
  const none = !found && (data != null || error != null)
  const folder = data?.folder ?? picked
  return (
    <>
      <p className={styles.note} role="status">
        {found
          ? `Your backup of ${formatDateTime(new Date(found.created_at))} still has it (${formatSize(found.bytes)}). Only this recording is copied back, so everything that is newer than the backup stays as it is.`
          : data
            ? (data.folder_problem ??
              (data.folder
                ? `No backup in ${data.folder} has it.`
                : 'No backup folder is chosen, so there is no backup to look in.'))
            : !error && 'Looking for it in your backups…'}
      </p>
      {error && (
        <p className={styles.error} role="alert">
          Your backups could not be looked through: {errorText(error)}
        </p>
      )}
      {/* Once used it stays, also while the app looks, so that it keeps the focus. */}
      {(none || picked !== '') && (
        <div className={styles.look}>
          <ChooseFolder label={folder ? 'Look in another folder' : 'Choose folder'} start={folder} onPick={onPick} />
        </div>
      )}
      {none && (
        <p className={styles.note}>
          You can still correct the summary by hand, with the pencil beside its date. A recording is kept for at most 24
          hours, so change a wrong language on the day of the meeting.
        </p>
      )}
    </>
  )
}

function LanguageSelect({ meeting, open, value, onChange }: { meeting: Meeting; open: boolean; value: string; onChange: (code: string) => void }) {
  const id = useId()
  const languages = useTranscriptLanguages(meeting.id, open)
  const all = (languages.data ?? []).filter((language) => language.code !== meeting.language)
  const usual = all.filter((language) => language.usual)
  const options = (list: typeof all) =>
    list.map((language) => (
      <option key={language.code} value={language.code}>
        {language.name}
      </option>
    ))
  return (
    <div className={styles.field}>
      <label htmlFor={id}>Language spoken</label>
      <select id={id} className={controls.select} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="" disabled>
          Choose a language
        </option>
        {usual.length > 0 ? (
          <>
            <optgroup label="In your other meetings">{options(usual)}</optgroup>
            <optgroup label="Others">{options(all.filter((language) => !language.usual))}</optgroup>
          </>
        ) : (
          options(all)
        )}
      </select>
      {languages.error && (
        <p className={styles.error} role="alert">
          The languages could not be loaded: {errorText(languages.error)}
        </p>
      )}
    </div>
  )
}

/** Why the engine cannot write the summary now. */
function notReady(engine: EngineStatus): string | null {
  if (!engine.usable) return engine.reason ?? 'The engine is not ready.'
  return engine.needs_choice ? 'The key in ANTHROPIC_API_KEY is not used until you choose Claude in the app.' : null
}

function WhatHappens({ meeting, onLeave }: { meeting: Meeting; onLeave: () => void }) {
  const engines = useEngines()
  const openSettings = use(OpenSettingsContext)
  const engine = findEngine(engines.data, meeting.engine)
  const problem = engine ? notReady(engine) : null
  const settings = useSettings().data
  const hours = settings?.audio_retention_hours
  const service = soundTo(settings)
  const until = meeting.has_audio && meeting.audio_delete_after ? formatDateTime(new Date(meeting.audio_delete_after)) : null
  return (
    <>
      <dl className={styles.what}>
        <dt>Written again</dt>
        <dd>The transcript, the summary, the tasks and decisions in it, and a title that the app wrote.</dd>
        <dt>Stays</dt>
        <dd>
          Your notes, the tags, a title you typed, and tasks you ticked, changed or added. Names you gave stay with the same voice,
          but voices you made one can become separate again. The summary you have now is kept as an earlier version.
          {meeting.series_id != null && ' What this meeting has in the decision log or the standup log stays as it is.'}
        </dd>
      </dl>
      <p className={styles.note}>
        The transcript you have now stays until the new one is ready. That can take a while.{' '}
        {service && `The parts of the recording with speech are sent to ${service.name} (${service.host}) to become text. `}
        {engine ? (cloudNotice(engine) ?? (service ? 'The text stays on this PC.' : 'Nothing leaves this PC.')) : whereUnchecked(engines) ? WHERE_UNCHECKED : ''}
      </p>
      {problem && (
        <p className={styles.note}>
          The new summary cannot be written now. {problem} The transcript is still written again, and you can try the summary
          again after it.{' '}
          <button
            type="button"
            className={styles.noteLink}
            onClick={() => {
              onLeave()
              openSettings(ENGINES_SECTION_ID)
            }}
          >
            Set up in Settings
          </button>
        </p>
      )}
      {until && (
        <p className={styles.note}>
          The recording is kept until {until}. After that, the language can only be changed when one of your backups has it.
        </p>
      )}
      {!meeting.has_audio && hours != null && (
        <p className={styles.note}>
          The recording is deleted again{' '}
          {hours === 0 ? 'as soon as it has been transcribed' : `after ${hours} ${hours === 1 ? 'hour' : 'hours'}`}.
        </p>
      )}
    </>
  )
}

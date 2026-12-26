import { useId, useState } from 'react'
import { errorText } from '../../api/errors'
import { useEngines, useTranscribeAgain, useTranscriptLanguages } from '../../api/queries'
import type { Meeting } from '../../api/types'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { cx } from '../../lib/cx'
import { cloudNotice, findEngine, WHERE_UNCHECKED, whereUnchecked } from '../../lib/engines'
import { formatDateTime } from '../../lib/format'
import controls from '../../styles/controls.module.css'
import styles from './MeetingLanguage.module.css'
import page from './MeetingPane.module.css'

/** The language of a processed meeting, by name. A wrong one is changed from here. */
export function MeetingLanguage({ meeting, name }: { meeting: Meeting; name: string }) {
  const [open, setOpen] = useState(false)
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
      <LanguageDialog meeting={meeting} name={name} open={open} onClose={() => setOpen(false)} />
    </>
  )
}

interface Props {
  meeting: Meeting
  /** The language the meeting is written in now. */
  name: string
  open: boolean
  onClose: () => void
}

/** Transcribes the meeting again in the language the person picks, or says why that can no longer be done. */
export function LanguageDialog({ meeting, name, open, onClose }: Props) {
  const [picked, setPicked] = useState('')
  const again = useTranscribeAgain(meeting.id)
  const close = () => {
    setPicked('')
    again.reset()
    onClose()
  }
  if (!meeting.has_audio) {
    return (
      <Dialog
        open={open}
        title="The language can no longer be changed"
        onClose={close}
        actions={<Button onClick={close}>Close</Button>}
      >
        <SoundGone meeting={meeting} name={name} />
      </Dialog>
    )
  }
  return (
    <Dialog
      open={open}
      title="Change the language"
      onClose={close}
      actions={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={picked === '' || again.isPending}
            onClick={() => again.mutate(picked, { onSuccess: close })}
          >
            {again.isPending ? 'Starting…' : 'Transcribe again'}
          </Button>
        </>
      }
    >
      <p>This meeting was written in {name}. Choose the language that was spoken to have it transcribed again.</p>
      <LanguageSelect meeting={meeting} open={open} value={picked} onChange={setPicked} />
      <WhatHappens meeting={meeting} />
      {again.error && (
        <p className={styles.error} role="alert">
          Not started: {errorText(again.error)}
        </p>
      )}
    </Dialog>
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
      <select id={id} className={controls.select} value={value} disabled={all.length === 0} onChange={(e) => onChange(e.target.value)}>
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

function WhatHappens({ meeting }: { meeting: Meeting }) {
  const engines = useEngines()
  const engine = findEngine(engines.data, meeting.engine)
  const until = meeting.audio_delete_after ? formatDateTime(new Date(meeting.audio_delete_after)) : null
  return (
    <>
      <dl className={styles.what}>
        <dt>Written again</dt>
        <dd>The transcript, the summary, and the tasks and decisions in it.</dd>
        <dt>Stays</dt>
        <dd>
          Your notes, the title and tags, the names you gave the speakers, and tasks you ticked, changed or added. The summary
          you have now is kept as an earlier version.
        </dd>
      </dl>
      <p className={styles.note}>
        The transcript you have now stays until the new one is ready. That can take a while.{' '}
        {engine ? (cloudNotice(engine) ?? 'Nothing leaves this PC.') : whereUnchecked(engines) ? WHERE_UNCHECKED : ''}
      </p>
      {until && <p className={styles.note}>The recording is kept until {until}. After that the language can no longer be changed.</p>}
    </>
  )
}

function SoundGone({ meeting, name }: { meeting: Meeting; name: string }) {
  const gone = meeting.audio_deleted_at ? formatDateTime(new Date(meeting.audio_deleted_at)) : null
  return (
    <>
      <p>
        This meeting was written in {name}. To write it in another language, AfterWords needs the recording, and that was
        deleted{gone ? ` on ${gone}` : ''}.
      </p>
      <p className={styles.note}>
        You can still correct the summary by hand, with the pencil beside its date. A recording is kept for at most 24 hours,
        so change a wrong language on the day of the meeting.
      </p>
    </>
  )
}

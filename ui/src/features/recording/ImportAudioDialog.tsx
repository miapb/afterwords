import { useEffect, useRef, useState, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useImportAudio, useSettings, useSetup, useSpeakersStatus } from '../../api/queries'
import type { EngineName } from '../../api/types'
import { Button } from '../../components/Button'
import { Checkbox } from '../../components/Checkbox'
import { Dialog } from '../../components/Dialog'
import { EngineSelect } from '../../components/EngineSelect'
import { Field } from '../../components/Field'
import { cx } from '../../lib/cx'
import { speakerDownloadNote } from '../../lib/speakers'
import { speechDownloadNote } from '../../lib/speechModel'
import { soundTo } from '../../lib/speechService'
import { canPickFile, onFileDrag, pickAudioFile } from '../../shell/shell'
import controls from '../../styles/controls.module.css'
import { TypeSelect } from '../meetingTypes/TypeSelect'
import styles from './ImportAudioDialog.module.css'

interface Props {
  /** The file to start with, as picked in Windows' dialog; null while closed. */
  file: string | null
  onClose: () => void
  onImported: (meetingId: number) => void
}

const AUDIO_FILE = /\.(wav|mp3|flac|ogg|m4a|mp4)$/i

export function ImportAudioDialog({ file, onClose, onImported }: Props) {
  // The dialog sees what is typed, but not a file that is chosen again or dropped.
  const [replaced, setReplaced] = useState(false)
  const close = () => {
    setReplaced(false)
    onClose()
  }
  return (
    <Dialog open={file != null} title="Import an audio file" onClose={close} closeOutside={!replaced}>
      {file != null && <ImportForm file={file} onReplaced={() => setReplaced(true)} onCancel={close} onImported={onImported} />}
    </Dialog>
  )
}

interface FormProps {
  file: string
  onReplaced: () => void
  onCancel: () => void
  onImported: Props['onImported']
}

function ImportForm({ file, onReplaced, onCancel, onImported }: FormProps) {
  const settings = useSettings()
  const importAudio = useImportAudio()
  const [path, setPath] = useState(file)
  const [title, setTitle] = useState('')
  const [engine, setEngine] = useState<EngineName | null>(null)
  const [typeId, setTypeId] = useState<number | null>(null)
  const [labelSpeakers, setLabelSpeakers] = useState<boolean | null>(null)
  // As for a recording: nothing starts before the defaults are here, so a missing answer can never pick the cloud engine.
  const ready = settings.data != null
  const chosenEngine = engine ?? settings.data?.default_engine ?? 'ollama'
  const chosenLabels = labelSpeakers ?? settings.data?.label_speakers_default ?? false
  const downloadNote = speakerDownloadNote(useSpeakersStatus().data)
  const service = soundTo(settings.data)
  const speechDownload = speechDownloadNote(useSetup().data)
  const speechNote = service
    ? `The parts with speech are sent to ${service.name} (${service.host}) to become text.`
    : speechDownload

  const replacedRef = useRef(onReplaced)
  useEffect(() => {
    replacedRef.current = onReplaced
  })

  const [dragging, setDragging] = useState(false)
  const [dropProblem, setDropProblem] = useState<string | null>(null)
  const desktop = canPickFile()
  useEffect(() => {
    if (!desktop) return
    let stop: (() => void) | null = null
    let gone = false
    void onFileDrag((state, paths) => {
      setDragging(state === 'over')
      if (state !== 'dropped') return
      const audio = paths.find((p) => AUDIO_FILE.test(p))
      if (audio) {
        setPath(audio)
        replacedRef.current()
      }
      setDropProblem(audio ? null : 'That is not a WAV, MP3, FLAC, OGG, M4A or MP4 file.')
    })
      .then((unlisten) => {
        if (gone) unlisten()
        else stop = unlisten
      })
      // Choose file and the typed path still work.
      .catch(() => undefined)
    return () => {
      gone = true
      stop?.()
    }
  }, [desktop])

  const choose = () => {
    void pickAudioFile()
      .then((picked) => {
        if (!picked) return
        setPath(picked)
        onReplaced()
        setDropProblem(null)
      })
      // The typed path still works.
      .catch(() => undefined)
  }

  const submit = (event: SubmitEvent) => {
    event.preventDefault()
    if (!ready || !path.trim() || importAudio.isPending) return
    importAudio.mutate(
      { path: path.trim(), title: title.trim() || null, engine: chosenEngine, label_speakers: chosenLabels, type_id: typeId },
      { onSuccess: (meeting) => onImported(meeting.id) },
    )
  }

  return (
    <form onSubmit={submit} className={styles.form}>
      <Field label="File" hint={desktop ? 'Drop a WAV, MP3, FLAC, OGG, M4A or MP4 file on this window, or choose one.' : 'WAV, MP3, FLAC, OGG, M4A or MP4.'}>
        {(id, hint) => (
          <div className={cx(styles.fileRow, dragging && styles.fileRowDrop)}>
            <input
              id={id}
              aria-describedby={hint}
              className={controls.input}
              value={path}
              maxLength={1000}
              spellCheck={false}
              autoFocus={!file}
              onChange={(e) => {
                setPath(e.target.value)
                setDropProblem(null)
              }}
            />
            {desktop && <Button onClick={choose}>Choose file</Button>}
          </div>
        )}
      </Field>
      <Field label="Title" hint="Optional. Empty uses the file's name.">
        {(id, hint) => (
          <input
            id={id}
            aria-describedby={hint}
            className={controls.input}
            value={title}
            maxLength={300}
            autoFocus={!!file}
            onChange={(e) => setTitle(e.target.value)}
          />
        )}
      </Field>
      <Field label="Meeting type" hint="Decides the sections of the summary.">
        {(id, hint) => <TypeSelect id={id} describedBy={hint} value={typeId} onChange={setTypeId} />}
      </Field>
      <Field label="Summary engine">
        {(id) => <EngineSelect id={id} value={chosenEngine} onChange={setEngine} disabled={!ready} />}
      </Field>
      <Checkbox
        label="Label speakers"
        checked={chosenLabels}
        onChange={setLabelSpeakers}
        disabled={!ready}
        hint={chosenLabels ? downloadNote : null}
      />
      {speechNote && <p className={styles.consent}>{speechNote}</p>}
      {settings.isPending && <p className={styles.consent}>Loading your default engine…</p>}
      {settings.isError && (
        <p className={styles.error} role="alert">
          Your settings could not be loaded, so the import cannot start yet. {errorText(settings.error)}{' '}
          <Button size="sm" variant="accent" onClick={() => void settings.refetch()}>
            Try again
          </Button>
        </p>
      )}
      {importAudio.isPending && (
        <p className={styles.consent} role="status">
          Closing this dialog does not stop the import. The meeting shows up in the list when the copy is done.
        </p>
      )}
      {dropProblem && (
        <p className={styles.error} role="alert">
          {dropProblem}
        </p>
      )}
      {importAudio.error && (
        <p className={styles.error} role="alert">
          Not imported: {errorText(importAudio.error)}
        </p>
      )}
      <div className={styles.actions}>
        <Button variant="ghost" onClick={onCancel}>
          {importAudio.isPending ? 'Close' : 'Cancel'}
        </Button>
        <Button type="submit" variant="primary" disabled={!ready || !path.trim() || importAudio.isPending}>
          {importAudio.isPending ? 'Copying the audio…' : 'Import and transcribe'}
        </Button>
      </div>
    </form>
  )
}

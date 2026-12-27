import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { errorText } from '../../api/errors'
import { keys, useBackup, useSetBackupFolder, useSetBackupSchedule, useStartBackup } from '../../api/queries'
import type { BackupStatus } from '../../api/types'
import { Button } from '../../components/Button'
import { ProgressBar } from '../../components/ProgressBar'
import { ErrorState, Loading } from '../../components/States'
import { SCHEDULE_OPTIONS, endText, lastBackupText, progressText, scheduleText, skippedText } from '../../lib/backup'
import { cleanFolder } from '../../lib/folderPath'
import { ChooseFolder } from './ChooseFolder'
import { RestoreSettings } from './RestoreSettings'
import { SelectField, TextField } from './fields'
import styles from './SettingsPage.module.css'

export function BackupSettings() {
  const status = useBackup()
  const heading = useRef<HTMLHeadingElement>(null)
  return (
    <section id="backup" className={styles.section} aria-labelledby="backup-title">
      <h2 ref={heading} id="backup-title" className={styles.sectionTitle} tabIndex={-1}>
        Backup
      </h2>
      <p className={styles.sectionText}>
        Copies the database, settings and audio to a new folder inside the one you choose, on a schedule and when
        you press Back up now.
      </p>
      {status.isPending && <Loading label="Loading the backup status" />}
      {status.isError && <ErrorState error={status.error} onRetry={() => void status.refetch()} />}
      {status.data && <Backup status={status.data} onRemoved={() => heading.current?.focus()} />}
    </section>
  )
}

function Backup({ status, onRemoved }: { status: BackupStatus; onRemoved: () => void }) {
  const setFolder = useSetBackupFolder()
  const setSchedule = useSetBackupSchedule()
  const start = useStartBackup()
  // null while the field is not being edited: it then follows the saved folder.
  const [draft, setDraft] = useState<string | null>(null)
  const [message, setMessage] = useState('')

  // Announces the end once, when a poll first finds the run gone.
  const [seen, setSeen] = useState(status)
  if (status !== seen) {
    if (seen.running && !status.running) setMessage(endText(status))
    setSeen(status)
  }
  const queryClient = useQueryClient()
  const lastMade = status.last?.created_at
  useEffect(() => {
    // A new backup, or another backup folder, changes what can be restored.
    void queryClient.invalidateQueries({ queryKey: keys.restores })
  }, [queryClient, lastMade, status.folder])

  const running = status.running
  const blocked = running != null || status.folder_problem != null || setFolder.isPending
  const failure = running ? null : status.last_failure
  const skipped = status.last && !running ? skippedText(status.last) : null

  const saveFolder = (value = draft) => {
    if (value == null) return
    const folder = cleanFolder(value)
    // An emptied field is not taken as "forget the folder": Remove folder says that.
    if (folder === status.folder || folder === '') {
      setDraft(null)
      setFolder.reset()
      return
    }
    setFolder.mutate(folder, { onSuccess: () => setDraft(null) })
  }

  const removeFolder = () => {
    setFolder.mutate('', {
      onSuccess: () => {
        setDraft(null)
        setMessage('Backup folder removed. Backups already made were not touched.')
        onRemoved()
      },
    })
  }

  const backUp = () => {
    if (blocked || start.isPending) return
    start.mutate(undefined, {
      onSuccess: (s) => setMessage(s.running ? 'Backup started.' : endText(s)),
    })
  }

  return (
    <>
      <div className={styles.form}>
        <TextField
          label="Backup folder"
          hint="Backups include the audio and are not encrypted. A folder that syncs to a cloud drive, such as OneDrive, sends them to that service."
          placeholder="D:\Backups"
          maxLength={1000}
          value={draft ?? status.folder}
          onChange={(v) => {
            setDraft(v)
            setFolder.reset()
          }}
          onBlur={() => saveFolder()}
          after={
            <ChooseFolder
              start={draft ?? status.folder}
              onPick={(folder) => {
                setDraft(folder)
                saveFolder(folder)
              }}
            />
          }
        />
        {setFolder.isError && (
          <p className={styles.error} role="alert">
            {errorText(setFolder.error)}
          </p>
        )}
        {!setFolder.isError && status.folder !== '' && status.folder_problem && (
          <p className={styles.warning}>{status.folder_problem}</p>
        )}
        <SelectField
          label="Back up automatically"
          hint={scheduleText(status)}
          value={String(status.every_days)}
          options={SCHEDULE_OPTIONS}
          onChange={(v) => setSchedule.mutate(Number(v) as 0 | 1 | 7)}
        />
        {setSchedule.isError && (
          <p className={styles.error} role="alert">
            {errorText(setSchedule.error)}
          </p>
        )}
      </div>

      <div className={styles.formActions}>
        <Button variant="secondary" aria-disabled={blocked || start.isPending} onClick={backUp}>
          {running ? 'Backing up…' : 'Back up now'}
        </Button>
        {status.folder !== '' && !running && (
          <Button variant="ghost" disabled={setFolder.isPending} onClick={removeFolder}>
            Remove folder
          </Button>
        )}
        {start.isError ? (
          <span className={styles.error} role="alert">
            {errorText(start.error)}
          </span>
        ) : (
          status.folder === '' && <span className={styles.hint}>{status.folder_problem}</span>
        )}
      </div>

      {running && (
        <div className={styles.backupProgress}>
          <ProgressBar value={running.progress} label="Backup progress" />
          <p className={styles.hint}>{progressText(running)}</p>
        </div>
      )}

      <dl className={styles.backupFacts}>
        <dt>Last backup</dt>
        <dd>
          {status.last ? (
            <>
              {lastBackupText(status.last)}
              <span className={styles.backupPath}>{status.last.folder}</span>
            </>
          ) : (
            'Never backed up.'
          )}
        </dd>
      </dl>
      {skipped && <p className={styles.hint}>{skipped}</p>}
      {failure && <p className={styles.error}>The last backup failed. {failure.error}</p>}

      <p className={styles.hint}>
        AfterWords also copies its database, without audio, to{' '}
        <span className={styles.backupPath}>{status.automatic_folder}</span>: once a day when something changed (the
        newest {status.daily_keep} are kept) and before each upgrade (the newest {status.automatic_keep}). These copies
        are on the same drive, so they do not replace a backup.
        {/* An older service has no such copies and sends no count. */}
        {'retention_count' in status && status.retention_count > 0 && (
          <>
            {' '}
            Before old meetings are deleted, the database is copied there too, kept apart: the newest{' '}
            {status.retention_keep} of those are kept ({status.retention_count} now).
          </>
        )}
      </p>
      <RestoreSettings disabled={running != null} />
      <p className="visually-hidden" role="status">
        {message}
      </p>
    </>
  )
}

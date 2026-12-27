import { useState } from 'react'
import { useRetention, useRetentionPreview, useRunRetention, useUpdateSettings } from '../../api/queries'
import { errorText } from '../../api/errors'
import type { Settings, SettingsPatch } from '../../api/types'
import { Button } from '../../components/Button'
import { Checkbox } from '../../components/Checkbox'
import { Field } from '../../components/Field'
import {
  archiveCountText,
  daysProblem,
  DEFAULT_ARCHIVE_DAYS,
  DEFAULT_DELETE_DAYS,
  deleteCountText,
  lastRunText,
  MAX_DAYS,
  MIN_DAYS,
  needsConfirm,
} from '../../lib/retention'
import { useSavedFlash } from '../../lib/useSavedFlash'
import controls from '../../styles/controls.module.css'
import { SavedStatus } from './SavedStatus'
import { cx } from '../../lib/cx'
import styles from './SettingsPage.module.css'

interface Rule {
  on: boolean
  text: string
}

const ruleOf = (days: number | null | undefined, fallback: number): Rule => ({
  on: days != null,
  text: String(days ?? fallback),
})

const meetingsText = (n: number) => (n === 1 ? '1 meeting' : `${n} meetings`)

/** The days a rule asks for: null when off, NaN when the text is not a whole number. */
function chosenDays(rule: Rule): number | null {
  if (!rule.on) return null
  return /^\d+$/.test(rule.text.trim()) ? Number(rule.text.trim()) : NaN
}

export function RetentionSettings({ settings }: { settings: Settings }) {
  const savedArchive = settings.archive_after_days ?? null
  const savedDelete = settings.delete_after_days ?? null
  const [archive, setArchive] = useState(() => ruleOf(savedArchive, DEFAULT_ARCHIVE_DAYS))
  const [remove, setRemove] = useState(() => ruleOf(savedDelete, DEFAULT_DELETE_DAYS))
  const update = useUpdateSettings()
  const saved = useSavedFlash()
  const run = useRunRetention()
  const [confirmMany, setConfirmMany] = useState(false)
  // The last run's time when a run was asked for here: polled until a newer run shows.
  const [waitingAfter, setWaitingAfter] = useState<string | null | undefined>(undefined)
  const status = useRetention(true, waitingAfter !== undefined)
  const lastRun = status.data?.last_run ?? null
  if (waitingAfter !== undefined && (lastRun?.ran_at ?? null) !== waitingAfter) setWaitingAfter(undefined)
  const heldBack = lastRun?.outcome === 'skipped_too_many' && lastRun.would_delete ? lastRun.would_delete : null

  const archiveDays = chosenDays(archive)
  const deleteDays = chosenDays(remove)
  const problem = daysProblem(archiveDays, deleteDays)
  const previewArchive = archiveDays != null && !Number.isNaN(archiveDays) && problem == null ? archiveDays : null
  const previewDelete = deleteDays != null && !Number.isNaN(deleteDays) && problem == null ? deleteDays : null
  const preview = useRetentionPreview(previewArchive, previewDelete, previewArchive != null || previewDelete != null)
  const counts = preview.data
  // Only counts for the days shown now: an earlier answer stays while the next one loads.
  const deleteCount = counts?.delete_days === previewDelete ? counts.delete_count : null
  const archiveCount = counts?.archive_days === previewArchive ? counts.archive_count : null
  const confirming = problem == null && deleteDays !== savedDelete && needsConfirm(savedDelete, deleteDays)

  const save = (nextArchive: Rule, nextDelete: Rule, { confirmed = false } = {}) => {
    const a = chosenDays(nextArchive)
    const d = chosenDays(nextDelete)
    if (daysProblem(a, d) != null) return
    const patch: SettingsPatch = {}
    if (a !== savedArchive) patch.archive_after_days = a
    // Deleting sooner waits for the confirm step; the rest of the change is saved now.
    if (d !== savedDelete && (confirmed || !needsConfirm(savedDelete, d))) patch.delete_after_days = d
    if (Object.keys(patch).length === 0) return
    update.mutate(patch, { onSuccess: () => saved.show() })
  }

  const cancelDelete = () => {
    const back = ruleOf(savedDelete, Number.isNaN(deleteDays) || deleteDays == null ? DEFAULT_DELETE_DAYS : deleteDays)
    setRemove(back)
    update.reset()
  }

  return (
    <section id="old-meetings" className={styles.section} aria-labelledby="old-meetings-title">
      <div className={styles.sectionHead}>
        <h2 id="old-meetings-title" className={styles.sectionTitle} tabIndex={-1}>
          Old meetings
        </h2>
        <SavedStatus saved={saved.visible} error={update.error} />
      </div>
      <p className={styles.sectionText}>
        Run once a day in the background, never during a recording.
      </p>

      <div className={styles.retentionRule}>
        <Checkbox
          label="Archive old meetings"
          hint="Archived meetings leave the meeting list and are left out of search unless “Also search archived meetings” is on. They can be unarchived."
          checked={archive.on}
          onChange={(on) => {
            const next = { ...archive, on }
            setArchive(next)
            save(next, remove)
          }}
        />
        {archive.on && (
          <DaysField
            label="Archive after (days)"
            value={archive.text}
            onChange={(text) => setArchive({ ...archive, text })}
            onBlur={() => save(archive, remove)}
            count={archiveCount != null && previewArchive != null ? archiveCountText(archiveCount, previewArchive) : null}
          />
        )}
      </div>

      <div className={styles.retentionRule}>
        <Checkbox
          label="Delete old meetings"
          hint="Deleted meetings cannot be brought back. Before a run deletes anything, a copy of the database is made."
          checked={remove.on}
          onChange={(on) => {
            const next = { ...remove, on }
            setRemove(next)
            save(archive, next)
          }}
        />
        {remove.on && (
          <DaysField
            label="Delete after (days)"
            value={remove.text}
            onChange={(text) => setRemove({ ...remove, text })}
            onBlur={() => save(archive, remove)}
            count={deleteCount != null && previewDelete != null ? deleteCountText(deleteCount, previewDelete) : null}
          />
        )}
      </div>

      {problem && (
        <p className={styles.error} role="alert">
          {problem} Not saved.
        </p>
      )}

      {confirming && deleteDays != null && (
        <div className={styles.form} role="group" aria-label="Confirm deleting old meetings">
          <p className={styles.retentionConfirm}>
            {deleteCount != null ? deleteCountText(deleteCount, deleteDays) : `Counting meetings older than ${deleteDays} days…`}{' '}
            They are deleted at the next run, within a day, and cannot be brought back.
          </p>
          <div className={cx(styles.formActions, styles.formEnd)}>
            <Button size="sm" variant="ghost" onClick={cancelDelete}>
              Cancel
            </Button>
            <Button
              size="sm"
              variant="danger"
              aria-disabled={deleteCount == null || update.isPending}
              onClick={() => {
                if (deleteCount == null || update.isPending) return
                save(archive, remove, { confirmed: true })
              }}
            >
              {deleteCount == null ? 'Delete old meetings' : `Delete ${meetingsText(deleteCount)}`}
            </Button>
          </div>
        </div>
      )}

      <p className={styles.hint}>{waitingAfter !== undefined ? 'Running the rules now…' : lastRunText(lastRun)}</p>

      {heldBack != null && savedDelete != null && waitingAfter === undefined && !confirmMany && (
        <div className={styles.formActions}>
          <Button size="sm" variant="ghost" onClick={() => setConfirmMany(true)}>
            Delete {meetingsText(heldBack)} now…
          </Button>
        </div>
      )}

      {heldBack != null && savedDelete != null && confirmMany && (
        <div className={styles.form} role="group" aria-label="Confirm deleting many meetings">
          <p className={styles.retentionConfirm}>
            {deleteCountText(heldBack, savedDelete)} That is {heldBack} of {lastRun?.meeting_count ?? 'all'} meetings.
            They are deleted now and cannot be brought back.
          </p>
          <div className={cx(styles.formActions, styles.formEnd)}>
            <Button size="sm" variant="ghost" onClick={() => setConfirmMany(false)}>
              Cancel
            </Button>
            <Button
              size="sm"
              variant="danger"
              aria-disabled={run.isPending}
              onClick={() => {
                if (run.isPending) return
                setWaitingAfter(lastRun?.ran_at ?? null)
                setConfirmMany(false)
                run.mutate(heldBack, { onError: () => setWaitingAfter(undefined) })
              }}
            >
              Delete {meetingsText(heldBack)}
            </Button>
          </div>
        </div>
      )}
      {run.error != null && (
        <p className={styles.error} role="alert">
          {errorText(run.error)}
        </p>
      )}
    </section>
  )
}

function DaysField({
  label,
  value,
  onChange,
  onBlur,
  count,
}: {
  label: string
  value: string
  onChange: (text: string) => void
  onBlur: () => void
  count: string | null
}) {
  return (
    <Field label={label} hint={count ?? `From ${MIN_DAYS} to ${MAX_DAYS} days, counted from when the meeting started.`}>
      {(id, describedBy) => (
        <input
          id={id}
          type="number"
          inputMode="numeric"
          className={`${controls.input} ${styles.number}`}
          aria-describedby={describedBy}
          value={value}
          min={MIN_DAYS}
          max={MAX_DAYS}
          step={1}
          onChange={(e) => onChange(e.target.value)}
          onBlur={onBlur}
          onKeyDown={(e) => {
            if (e.key === 'Enter') onBlur()
          }}
        />
      )}
    </Field>
  )
}

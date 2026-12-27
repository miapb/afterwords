import { useState } from 'react'
import { errorText } from '../../api/errors'
import { useDeleteSeries, useRenameSeries, useSeries, useSetSeriesType } from '../../api/queries'
import type { Series } from '../../api/types'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { ErrorState, Loading } from '../../components/States'
import { useSavedFlash } from '../../lib/useSavedFlash'
import controls from '../../styles/controls.module.css'
import { TypeSelect } from '../meetingTypes/TypeSelect'
import { SavedStatus } from './SavedStatus'
import styles from './SettingsPage.module.css'

const count = (n: number, one: string) => `${String(n)} ${n === 1 ? one : `${one}s`}`

export function SeriesSettings() {
  const series = useSeries()
  const rename = useRenameSeries()
  const setType = useSetSeriesType()
  const saved = useSavedFlash()
  return (
    <section id="series" className={styles.section} aria-labelledby="series-title">
      <div className={styles.sectionHead}>
        <h2 id="series-title" className={styles.sectionTitle} tabIndex={-1}>
          Series
        </h2>
        <SavedStatus saved={saved.visible} error={rename.error ?? setType.error} />
      </div>
      <p className={styles.sectionText}>
        A series holds meetings that repeat, with one decision log and one type. A new type counts for
        meetings to come. Put a meeting in one with Series under its title.
      </p>
      {series.isPending && <Loading label="Loading series" />}
      {series.isError && <ErrorState error={series.error} onRetry={() => void series.refetch()} />}
      {series.data && series.data.length > 0 && (
        <ul className={styles.tagRows}>
          {series.data.map((s) => (
            <li key={s.id}>
              <SeriesRow
                series={s}
                setType={(type_id) => setType.mutate({ id: s.id, type_id }, { onSuccess: saved.show })}
                rename={(name, onError) => rename.mutate({ id: s.id, name }, { onSuccess: saved.show, onError })}
              />
            </li>
          ))}
        </ul>
      )}
      {series.data?.some((s) => s.kind === 'standup') && (
        <p className={styles.hint}>
          A series leaves the standup log when it gets another type than Standup. What is logged is kept, and comes
          back with the Standup type.
        </p>
      )}
      {series.data?.length === 0 && <p className={styles.hint}>No series yet.</p>}
    </section>
  )
}

interface RowProps {
  series: Series
  rename: (name: string, onError: () => void) => void
  setType: (typeId: number) => void
}

function SeriesRow({ series, rename, setType }: RowProps) {
  const [name, setName] = useState(series.name)
  const [confirm, setConfirm] = useState(false)
  const remove = useDeleteSeries()

  const saveName = () => {
    const typed = name.trim()
    if (!typed) setName(series.name)
    // A refused name gives way to the one the series still has.
    else if (typed !== series.name) rename(typed, () => setName(series.name))
  }

  return (
    <div className={`${styles.tagRow} ${styles.seriesRow}`}>
      <input
        className={controls.input}
        aria-label={`Name of series ${series.name}`}
        value={name}
        maxLength={80}
        onChange={(e) => setName(e.target.value)}
        onBlur={saveName}
        onKeyDown={(e) => {
          // Leaving the field saves, so Enter does not save the same name twice.
          if (e.key === 'Enter') e.currentTarget.blur()
        }}
      />
      <TypeSelect ariaLabel={`Type of ${series.name}`} value={series.type_id} onChange={setType} />
      <span className={`${styles.tagCount} num`}>{count(series.meetings, 'meeting')}</span>
      <Button icon="trash" size="sm" variant="ghost" onClick={() => setConfirm(true)} aria-label={`Delete the series ${series.name}`}>
        Delete
      </Button>
      <Dialog
        open={confirm}
        title={`Delete the series “${series.name}”?`}
        onClose={() => setConfirm(false)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setConfirm(false)} autoFocus>
              Cancel
            </Button>
            <Button
              variant="danger"
              disabled={remove.isPending}
              onClick={() => remove.mutate({ id: series.id, with_decisions: series.decisions > 0 }, { onSuccess: () => setConfirm(false) })}
            >
              Delete series
            </Button>
          </>
        }
      >
        <p>
          {series.meetings > 0 && `Its ${count(series.meetings, 'meeting')} and their summaries are kept, without a series. `}
          {series.decisions > 0 && `Its decision log with ${count(series.decisions, 'decision')} is deleted. `}
          {series.kind === 'standup' && 'It is no longer shown in the standup log. '}
          This cannot be undone.
        </p>
        {remove.error && (
          <p className={styles.error} role="alert">
            Not deleted: {errorText(remove.error)}
          </p>
        )}
      </Dialog>
    </div>
  )
}

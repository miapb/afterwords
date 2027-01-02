import { useState } from 'react'
import { useUsage } from '../../api/queries'
import type { Usage } from '../../api/types'
import { ErrorState, Loading } from '../../components/States'
import { formatDate } from '../../lib/format'
import {
  averageText,
  costText,
  countedText,
  countText,
  hasSound,
  leftOutText,
  periods,
  PURPOSE_NAMES,
  soundText,
  usedText,
  type Period,
  type PeriodId,
} from '../../lib/usage'
import { useToday } from '../../lib/useToday'
import { SelectField } from './fields'
import page from './SettingsPage.module.css'
import styles from './UsageSettings.module.css'

/** What the summary engines have used and cost, for the periods bills go by. */
export function UsageSettings() {
  const [chosen, setChosen] = useState<PeriodId>('month')
  const today = useToday()
  const all = periods(today)
  const period = all.find((p) => p.id === chosen) ?? all[0]
  const total = useUsage(period).data?.total
  return (
    <section id="usage" className={page.section} aria-labelledby="usage-title">
      <h2 id="usage-title" className={page.sectionTitle} tabIndex={-1}>
        Usage and cost
      </h2>
      <p className={page.sectionText}>
        What the services and summary engines have used. Services charge by the token, a short piece of text: for the tokens
        sent to them and for the ones they write, a model’s own thinking included. A service that turns speech into text
        charges by how much sound it gets.
      </p>
      {/* The amount is outside the details, so a screen reader hears it change with the period. */}
      <div className={styles.period}>
        <SelectField
          label="Period"
          value={chosen}
          onChange={(id) => setChosen(id as PeriodId)}
          options={all.map((p) => ({ value: p.id, label: p.label }))}
        />
      </div>
      <p className={styles.total} role="status">
        {total && (
          <>
            <span className={styles.amount}>{costText(total)}</span>
            <span className={styles.quiet}>{usedText(total)}</span>
          </>
        )}
      </p>
      <Details period={period} />
    </section>
  )
}

function Details({ period }: { period: Period }) {
  const usage = useUsage(period)
  if (usage.isPending) return <Loading label="Loading usage" />
  if (usage.isError) return <ErrorState error={usage.error} onRetry={() => void usage.refetch()} />
  const { total, first_at, prices_checked } = usage.data
  if (first_at == null) {
    return <p className={page.sectionText}>Nothing is counted yet. Usage is counted from your next summary on.</p>
  }
  const leftOut = leftOutText(total)
  return (
    <>
      {total.answers === 0 ? (
        <p className={page.sectionText}>Nothing was used in this period.</p>
      ) : (
        <Tables usage={usage.data} />
      )}
      {leftOut && <p className={page.sectionText}>{leftOut}</p>}
      <div className={page.form}>
        <p className={page.hint}>
          “About” means an estimate: the tokens the service counted, or the length of the sound, times its public prices on{' '}
          {formatDate(new Date(`${prices_checked}T00:00:00`))}, in US dollars. Tax and your own discounts are not in it.
          What you pay is on the service’s own bill.
        </p>
        <p className={page.hint}>
          Counted since {formatDate(new Date(first_at))}, deleted meetings included. Connection tests, and requests that
          failed before an answer came, are not counted.
        </p>
      </div>
    </>
  )
}

function Tables({ usage }: { usage: Usage }) {
  return (
    <>
      <div className={styles.scroll}>
        <table className={styles.table}>
          <caption>By model</caption>
          <thead>
            <tr>
              <th scope="col">Model</th>
              <th scope="col">Sent</th>
              <th scope="col">Written</th>
              <th scope="col">Cost</th>
            </tr>
          </thead>
          <tbody>
            {usage.models.map((t) => (
              <tr key={`${t.engine} ${t.engine_display_name ?? ''} ${t.model}`}>
                <th scope="row">
                  {t.model}
                  <span className={styles.quiet}>{t.engine_display_name ?? t.engine}</span>
                </th>
                <td>{hasSound(t) ? soundText(t) : countedText(t, t.input_tokens)}</td>
                <td>{hasSound(t) ? '–' : countedText(t, t.output_tokens)}</td>
                <td>{costText(t)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className={styles.scroll}>
        <table className={styles.table}>
          <caption>By what it was for</caption>
          <thead>
            <tr>
              <th scope="col">Used for</th>
              <th scope="col">Times</th>
              <th scope="col">Average</th>
              <th scope="col">Cost</th>
            </tr>
          </thead>
          <tbody>
            {usage.purposes.map((t) => (
              <tr key={t.purpose}>
                <th scope="row">{PURPOSE_NAMES[t.purpose]}</th>
                <td>{countText(t.runs)}</td>
                <td>{averageText(t) ?? '–'}</td>
                <td>{costText(t)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

import { useId, useState } from 'react'
import { useStandupLog } from '../../api/queries'
import type { StandupEntry, StandupSeriesLog } from '../../api/types'
import { ErrorState, Loading } from '../../components/States'
import { parseDayKey } from '../../lib/dates'
import controls from '../../styles/controls.module.css'
import decisions from '../decisions/Decisions.module.css'
import { SidebarButton } from '../sidebar/Sidebar'
import { PART_WORDS, byPerson } from './standupParts'
import styles from './Standups.module.css'

const dayText = (day: string) =>
  parseDayKey(day)?.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) ?? day

/** What each person said at the standups of a series, day by day, with the plans and blockers that keep coming back. */
export function StandupLogPage() {
  const log = useStandupLog()
  const [picked, setPicked] = useState<number | null>(null)
  const all = log.data ?? []
  const shown = all.find((s) => s.series_id === picked) ?? all[0]

  return (
    <div className={decisions.page}>
      <div className={decisions.bar}>
        <SidebarButton />
      </div>
      <div className={decisions.scroll}>
        <div className={decisions.reading}>
          {!shown && <h1 className={decisions.pageTitle}>Standup log</h1>}
          {log.isPending && <Loading label="Loading the standup log" />}
          {log.isError && <ErrorState title="The standup log could not be loaded" error={log.error} onRetry={() => void log.refetch()} />}
          {log.data && !shown && (
            <p className={decisions.muted}>
              No standup series yet. Put a meeting in a series with Series under its title, and make the series a standup.
            </p>
          )}
          {shown && (
            <>
              <header className={decisions.head}>
                <div className={decisions.headText}>
                  <p className={decisions.muted}>Standup log</p>
                  <h1 className={decisions.pageTitle}>{shown.name}</h1>
                  <p className={decisions.muted}>{summaryLine(shown)}</p>
                </div>
                {all.length > 1 && (
                  <select
                    aria-label="Series"
                    className={controls.select}
                    value={shown.series_id}
                    onChange={(e) => setPicked(Number(e.target.value))}
                  >
                    {all.map((s) => (
                      <option key={s.series_id} value={s.series_id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                )}
              </header>
              {shown.entries.length === 0 ? (
                <p className={decisions.callout}>
                  Nothing logged yet. New meetings in this series log their updates when they are processed. For earlier meetings, add them from the meeting's Standup tab.
                </p>
              ) : (
                <ol className={decisions.timeline}>
                  {byDay(shown.entries).map(([day, entries]) => (
                    <Day key={day} day={day} entries={entries} />
                  ))}
                </ol>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  )
}

function summaryLine(log: StandupSeriesLog) {
  const days = new Set(log.entries.map((e) => e.said_on)).size
  const people = new Set(log.entries.map((e) => e.person.toLowerCase())).size
  const repeats = log.entries.filter((e) => e.also_on.length > 0).length
  return [
    `${String(days)} ${days === 1 ? 'day' : 'days'} logged`,
    `${String(people)} ${people === 1 ? 'person' : 'people'}`,
    ...(repeats > 0 ? [`${String(repeats)} said before`] : []),
  ].join(' · ')
}

function byDay(entries: StandupEntry[]): [string, StandupEntry[]][] {
  const days = new Map<string, StandupEntry[]>()
  for (const e of entries) days.set(e.said_on, [...(days.get(e.said_on) ?? []), e])
  return [...days]
}

function Day({ day, entries }: { day: string; entries: StandupEntry[] }) {
  const headingId = useId()
  const meetings = [...new Set(entries.map((e) => e.meeting_id))]
  return (
    <li className={decisions.day} aria-labelledby={headingId}>
      <h2 id={headingId} className={decisions.dayTitle}>
        {dayText(day)}
        {meetings.length === 1 && (
          <a className={decisions.logLink} href={`#/meetings/${String(meetings[0])}`}>
            {entries[0]?.meeting_title ? <span lang={entries[0].meeting_language ?? undefined}>{entries[0].meeting_title}</span> : 'Open meeting'}
          </a>
        )}
      </h2>
      {byPerson(entries).map(([person, said]) => (
        <div key={person} className={styles.logPerson}>
          <h3 className={styles.personName}>{person}</h3>
          <ul className={decisions.entries}>
            {said.map((e) => (
              <li key={e.id} className={styles.logEntry}>
                <span className={styles.part} data-part={e.part}>
                  {PART_WORDS[e.part]}
                </span>
                <p className={decisions.entryText}>
                  <span lang={e.meeting_language ?? undefined}>{e.text}</span>
                  {e.also_on.length > 0 && (
                    <span className={styles.repeat}>
                      Also said {e.also_on.map(dayText).join(', ')}
                    </span>
                  )}
                </p>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </li>
  )
}

import { use, useEffect, useRef, useState } from 'react'
import { errorText } from '../../api/errors'
import { useActionItemActions, useActionItems, useMeeting, useMeetings, usePendingDecisions, usePeople } from '../../api/queries'
import type { ActionItem, Meeting, MeetingsQuery, RecordAs, RecordingStatus } from '../../api/types'
import { Button } from '../../components/Button'
import button from '../../components/Button.module.css'
import { Icon } from '../../components/Icon'
import { dueHint, formatDay, groupItems, hintMeaning, isMine, isOverdue, listedDay, ownerOf, setDate } from '../../lib/actionItems'
import { cx } from '../../lib/cx'
import { excerpt } from '../../lib/excerpt'
import { formatDayOf, formatLength, formatTime, isOtherYear } from '../../lib/format'
import { useToday } from '../../lib/useToday'
import controls from '../../styles/controls.module.css'
import { usePendingDeletesState } from '../meeting/pendingDeletesContext'
import { SidebarToggleContext } from '../sidebar/sidebarToggle'
import styles from './Home.module.css'
import { NextMeetings } from './NextMeetings'
import { WAVE } from './wave'

const MEETINGS = 5
const DECISIONS = 4
const ITEMS = 5

function heroText(m: Meeting, today: Date, open: number, overdue: number, found: number): string {
  const started = new Date(m.started_at)
  const when = [
    formatDayOf(started, today, { weekday: 'long', day: 'numeric', month: 'long' }),
    formatTime(started),
    // Kept on one line, so a break never parts the number from its unit.
    formatLength(m.duration_ms).replaceAll(' ', '\u00a0'),
  ].filter(Boolean).join(', ')
  const parts = [
    found > 0 ? `${String(found)} ${found === 1 ? 'decision' : 'decisions'} found` : null,
    open > 0 ? `${String(open)} open ${open === 1 ? 'action item' : 'action items'}${overdue > 0 ? `, ${String(overdue)} overdue` : ''}` : null,
  ].filter(Boolean)
  return parts.length > 0 ? `${when}. ${parts.join(' and ')}.` : `${when}.`
}

/** The owners of an item the user has with others; their own alone needs no name on this page. */
const sharedWith = (item: ActionItem) => (item.owners.length > 1 ? ownerOf(item) : null)

/** The item's day, or the words it is listed by, such as "Friday". Words whose day has passed say nothing here. */
function Due({ item, today }: { item: ActionItem; today: Date }) {
  const day = setDate(item)
  if (day) return `${formatDay(day, today)} · `
  const hint = dueHint(item)
  const meaning = hintMeaning(item, today)
  if (!hint || !meaning || !listedDay(item, today)) return null
  return (
    <>
      <span aria-hidden="true" title={meaning}>
        {hint}
      </span>
      <span className="visually-hidden">{meaning}</span>
      {' · '}
    </>
  )
}

interface Props {
  /** The meeting list's own query, so the page follows its filters. */
  query: MeetingsQuery
  recording: RecordingStatus | undefined
  /** Starts a recording; null while one cannot start. */
  onRecord: ((how: RecordAs) => void) | null
}

/** What shows before a meeting is picked: what the latest one was about, and what waits for the user. */
export function HomePage({ query, recording, onRecord }: Props) {
  // Stop was pressed, but a full disk holds it up.
  const stopped = (meetingId: number) => recording?.meeting_id === meetingId && recording.state === 'stopped'
  const today = useToday()
  const { tick } = useActionItemActions()
  const { pending } = usePendingDeletesState()
  const pendingIds = new Set(pending.map((p) => p.id))
  const meetings = (useMeetings(query).data ?? []).filter((m) => !pendingIds.has(m.id))
  const items = useActionItems({}).data ?? []
  const people = usePeople()
  const open = groupItems(items, today)
    .filter((g) => g.key !== 'done')
    .flatMap((g) => g.items)
  const mine = open.filter((i) => isMine(i, people.data ?? []))
  // Only for meetings in the list, so the section follows its filters.
  const meetingIds = new Set(meetings.map((m) => m.id))
  const decisions = (usePendingDecisions().data ?? []).filter((d) => meetingIds.has(d.meeting_id))

  const list = useRef<HTMLUListElement>(null)
  const more = useRef<HTMLAnchorElement>(null)
  const ticked = useRef<number | null>(null)
  const [said, setSaid] = useState('')
  const [allDecisions, setAllDecisions] = useState(false)
  // The ticked row leaves the list, so focus moves to the row that took its place.
  useEffect(() => {
    if (ticked.current == null) return
    const next = list.current?.querySelectorAll('input')[ticked.current] ?? more.current
    ticked.current = null
    next?.focus()
  }, [mine.length])
  const openIn = (meetingId: number) => open.filter((i) => i.meeting_id === meetingId).length
  const overdueIn = (meetingId: number) => open.filter((i) => i.meeting_id === meetingId && isOverdue(i, today)).length
  const foundIn = (meetingId: number) => decisions.find((d) => d.meeting_id === meetingId)?.count ?? 0
  const [latest, ...rest] = meetings
  // The side menu lists the same meetings, so they are here only while it is away.
  const earlier = use(SidebarToggleContext).away ? rest.slice(0, MEETINGS - 1) : []
  const detail = useMeeting(latest?.id ?? null)
  const about = excerpt(detail.data?.summary?.body_markdown ?? '')

  return (
    <section className={styles.home} aria-label="Start">
      <h1 className={styles.title}>{today.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })}</h1>
      <div className={styles.columns}>
        <div className={styles.wide}>
          {latest && (
            <a
              className={styles.hero}
              href={`#/meetings/${String(latest.id)}`}
            >
              <span className={styles.heroWave} aria-hidden="true">
                {WAVE.map((h, i) => (
                  <span key={i} style={{ height: `${String(h)}%` }} />
                ))}
              </span>
              <span className={styles.heroLabel}>{latest.status !== 'recording' ? 'Latest meeting' : stopped(latest.id) ? 'Recording stopped' : 'Recording now'}</span>
              <span lang={latest.text_language ?? undefined} className={styles.heroTitle}>{latest.title}</span>
              <span lang={about ? (latest.text_language ?? undefined) : undefined} className={cx(styles.heroText, 'num')}>
                {!detail.isPending && (about || heroText(latest, today, openIn(latest.id), overdueIn(latest.id), foundIn(latest.id)))}
              </span>
              <span className={styles.heroButton}>Open meeting</span>
            </a>
          )}
          {open.length > 0 && !people.isPending && (
            <section className={styles.group} aria-labelledby="home-items">
              <div className={styles.headingRow}>
                <h2 id="home-items" className={styles.heading}>
                  Your action items
                </h2>
                {mine.length > 0 && <span className={styles.pill}>{mine.length} open</span>}
              </div>
              <div className={styles.box}>
                {mine.length === 0 && people.isSuccess && (
                  <p className={styles.none}>
                    None of the {open.length === 1 ? 'open action items is' : `${String(open.length)} open action items are`} yours. Yours
                    are found by the name you give yourself under Participants in a meeting.
                  </p>
                )}
                {mine.length > 0 && (
                  <ul ref={list} className={styles.items}>
                    {mine.slice(0, ITEMS).map((item, index) => (
                      <li key={item.id} className={styles.item}>
                        <input
                          type="checkbox"
                          className={controls.check}
                          checked={item.done}
                          aria-label={`Done: ${item.task}`}
                          onChange={() => {
                            ticked.current = index
                            setSaid(`Marked done: ${item.task}`)
                            tick.mutate({ item, done: true })
                          }}
                        />
                        <a className={styles.text} href={`#/meetings/${String(item.meeting_id)}`}>
                          <span lang={item.meeting_language ?? undefined} className={styles.task}>{item.task}</span>
                          <span className={styles.meta}>
                            {isOverdue(item, today) && <span className={styles.overdue}>Overdue</span>}{' '}
                            {sharedWith(item) && `${sharedWith(item) ?? ''} · `}
                            <Due item={item} today={today} />
                            {item.meeting_title}
                          </span>
                        </a>
                      </li>
                    ))}
                  </ul>
                )}
                {tick.error && (
                  <p className={styles.error} role="alert">
                    Not marked done: {errorText(tick.error)}
                  </p>
                )}
                <a ref={more} className={cx(button.button, button.secondary, styles.more)} href="#/action-items">
                  {open.length === 1 ? 'See the open action item' : `All ${String(open.length)} open action items`}
                </a>
                <div className="visually-hidden" role="status">
                  {said}
                </div>
              </div>
            </section>
          )}
          {earlier.length > 0 && (
            <section className={styles.group} aria-labelledby="home-meetings">
              <h2 id="home-meetings" className={styles.heading}>
                Earlier meetings
              </h2>
              <ul className={styles.rows}>
                {earlier.map((m) => {
                  const started = new Date(m.started_at)
                  const waiting = openIn(m.id)
                  return (
                    <li key={m.id}>
                      <a className={styles.row} href={`#/meetings/${String(m.id)}`}>
                        <span className={cx(styles.date, 'num')}>
                          <span className={styles.day}>{started.getDate()}</span>
                          <span className={styles.month}>{started.toLocaleDateString(undefined, { month: 'short' })}</span>
                        </span>
                        <span className={styles.text}>
                          <span lang={m.text_language ?? undefined} className={styles.main}>{m.title}</span>
                          <span className={cx(styles.meta, 'num')}>{[isOtherYear(started, today) ? String(started.getFullYear()) : null, formatTime(started), formatLength(m.duration_ms)].filter(Boolean).join(' · ')}</span>
                        </span>
                        {m.status === 'recording' && (
                          <span className={styles.recording}>
                            {!stopped(m.id) && <span className={styles.liveDot} aria-hidden="true" />}
                            {stopped(m.id) ? 'Stopped' : 'Recording'}
                          </span>
                        )}
                        {waiting > 0 && <span className={styles.pill}>{waiting} open {waiting === 1 ? 'item' : 'items'}</span>}
                        <span className={styles.chevron} aria-hidden="true">
                          <Icon name="chevron" size={14} />
                        </span>
                      </a>
                    </li>
                  )
                })}
              </ul>
            </section>
          )}
        </div>
        <div className={styles.side}>
          <NextMeetings onRecord={onRecord} />
          {decisions.length > 0 && (
            <section className={styles.group} aria-labelledby="home-decisions">
              <h2 id="home-decisions" className={styles.heading}>
                Decisions to go through
              </h2>
              <ul className={styles.list}>
                {decisions.slice(0, allDecisions ? undefined : DECISIONS).map((d) => (
                  <li key={d.meeting_id}>
                    <a className={styles.card} href={`#/meetings/${String(d.meeting_id)}?tab=decisions`}>
                      <span className={styles.text}>
                        <span lang={d.language ?? undefined} className={styles.main}>{d.title}</span>
                        <span className={styles.meta}>
                          {d.count} found{d.series_id == null ? ' · no series yet' : ''}
                        </span>
                      </span>
                      <span className={styles.review}>Review {d.count === 1 ? 'decision' : `${String(d.count)} decisions`}</span>
                    </a>
                  </li>
                ))}
              </ul>
              {decisions.length > DECISIONS && (
                <Button className={styles.more} aria-expanded={allDecisions} onClick={() => setAllDecisions(!allDecisions)}>
                  {allDecisions ? 'Show fewer' : `Show all ${String(decisions.length)} meetings`}
                </Button>
              )}
            </section>
          )}
        </div>
      </div>
    </section>
  )
}

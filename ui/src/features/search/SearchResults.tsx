import { useRef, useState, type KeyboardEvent } from 'react'
import { useSearch } from '../../api/queries'
import type { MeetingsQuery, SearchHit, SearchMeeting } from '../../api/types'
import { Button } from '../../components/Button'
import { ErrorState, Loading } from '../../components/States'
import { cx } from '../../lib/cx'
import { dayKey, dayLabel } from '../../lib/dates'
import { formatTime, formatTimestamp, tagText } from '../../lib/format'
import { canSearch, hitFocus, sourceLabel, type HitFocus } from '../../lib/search'
import { useToday } from '../../lib/useToday'
import { usePendingDeletesState } from '../meeting/pendingDeletesContext'
import list from '../meetings/MeetingList.module.css'
import { SEARCH_INPUT_ID } from '../sidebar/searchFocus'
import styles from './SearchResults.module.css'

interface Props {
  q: string
  query: MeetingsQuery
  /** A tag or the archive filter narrows the search. */
  filtered: boolean
  /** Archived meetings are left out, and can be added. */
  archiving?: boolean
  selectedId: number | null
  selectedFocus: HitFocus | null
  onOpen: (meetingId: number, focus: HitFocus | null) => void
  onClear: () => void
}

export function SearchResults({ q, query, filtered, archiving = false, selectedId, selectedFocus, onOpen, onClear }: Props) {
  const ready = canSearch(q)
  const [withArchived, setWithArchived] = useState(false)
  const including = archiving && withArchived
  const results = useSearch(q.trim(), including ? { ...query, archived: 'include' } : query, ready)
  const listRef = useRef<HTMLDivElement>(null)
  const now = useToday()
  const { pending } = usePendingDeletesState()
  const pages = ready ? results.data?.pages : undefined
  const found = (pages?.flatMap((page) => page.meetings) ?? []).filter((r) => !pending.some((p) => p.id === r.meeting.id))
  const total = pages?.[0]?.total
  const updating = ready && results.isPlaceholderData

  // Up and Down move through meetings and hits; Up from the first goes back to the search box.
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    const items = [...(listRef.current?.querySelectorAll<HTMLElement>('[data-search-result]') ?? [])]
    const index = items.findIndex((el) => el === document.activeElement)
    if (index < 0) return
    event.preventDefault()
    if (event.key === 'ArrowUp' && index === 0) {
      document.getElementById(SEARCH_INPUT_ID)?.focus()
      return
    }
    items[event.key === 'ArrowDown' ? Math.min(items.length - 1, index + 1) : index - 1]?.focus()
  }

  return (
    <section className={list.list} data-side-list aria-label="Search">
      <p className={styles.count} aria-live="polite">
        {ready && (updating || (results.isFetching && total == null))
          ? 'Searching…'
          : total != null && total > 0 && (
              <span className="num">
                {total} {total === 1 ? 'meeting' : 'meetings'}
                {filtered ? ' in this filter' : ''}
              </span>
            )}
      </p>
      <div className={cx(list.scroll, updating && list.updating)} ref={listRef} onKeyDown={onKeyDown} aria-busy={updating}>
        {!ready && <p className={styles.note}>Keep typing: at least two letters. Transcripts, summaries and notes are searched.</p>}
        {ready && results.isPending && <Loading label="Searching" />}
        {ready && results.isError && !results.data && (
          <ErrorState title="The search failed" error={results.error} onRetry={() => void results.refetch()} />
        )}
        {total === 0 && (
          <div className={styles.none}>
            <p>No meetings match “{q.trim()}”.</p>
            {filtered && <p className={styles.note}>Only this filter was searched.</p>}
            <Button size="sm" variant="ghost" onClick={onClear} className={styles.clear}>
              Clear search
            </Button>
          </div>
        )}
        {found.length > 0 && (
          <ul className={styles.results} aria-label="Search results">
            {found.map((result) => (
              <li key={result.meeting.id}>
                <Result
                  result={result}
                  now={now}
                  selected={result.meeting.id === selectedId}
                  selectedFocus={result.meeting.id === selectedId ? selectedFocus : null}
                  onOpen={onOpen}
                />
              </li>
            ))}
          </ul>
        )}
        {ready && results.hasNextPage && (
          <div className={styles.more}>
            <Button size="sm" variant="ghost" onClick={() => void results.fetchNextPage()} disabled={results.isFetchingNextPage}>
              {results.isFetchingNextPage ? 'Loading…' : 'Show more meetings'}
            </Button>
          </div>
        )}
        {ready && archiving && total != null && (
          <div className={styles.more}>
            <Button size="sm" variant="ghost" aria-pressed={withArchived} onClick={() => setWithArchived(!withArchived)}>
              {withArchived ? 'Leave out archived meetings' : 'Also search archived meetings'}
            </Button>
          </div>
        )}
        {ready && results.isFetchNextPageError && (
          <p className={styles.note} role="alert">
            More results could not be loaded.
          </p>
        )}
      </div>
    </section>
  )
}

interface ResultProps {
  result: SearchMeeting
  now: Date
  selected: boolean
  selectedFocus: HitFocus | null
  onOpen: (meetingId: number, focus: HitFocus | null) => void
}

function Result({ result, now, selected, selectedFocus, onOpen }: ResultProps) {
  const { meeting, hits, hit_count } = result
  const started = new Date(meeting.started_at)
  const more = hit_count - hits.length
  const headingId = `result-${meeting.id}`
  const meetingCurrent = selected && (!selectedFocus || selectedFocus.tab === 'comparison')
  const tags = tagText(meeting.tags)
  return (
    <section aria-labelledby={headingId} className={styles.group}>
      <button
        type="button"
        data-search-result
        className={cx(styles.meeting, meetingCurrent && styles.selected, 'press')}
        aria-current={meetingCurrent ? 'true' : undefined}
        onClick={() => onOpen(meeting.id, null)}
      >
        <span id={headingId} lang={meeting.text_language ?? undefined} className={styles.title}>
          {meeting.title}
        </span>
        <span className={cx(styles.meta, 'num')}>
          <span>{dayLabel(dayKey(started), now)}</span>
          <span>{formatTime(started)}</span>
          {meeting.archived && <span>Archived</span>}
          {tags && <span className={styles.tags}>{tags}</span>}
        </span>
      </button>
      <ul className={styles.hits}>
        {hits.map((hit) => {
          const focus = hitFocus(hit)
          const current = selectedFocus?.tab === focus.tab && selectedFocus.line === focus.line
          return (
            <li key={`${hit.source}-${String(hit.segment_id ?? hit.note_id ?? hit.comparison_id)}`}>
              <button
                type="button"
                data-search-result
                className={cx(styles.hit, current && styles.selected, 'press')}
                aria-current={current ? 'true' : undefined}
                onClick={() => onOpen(meeting.id, focus)}
              >
                <HitSource hit={hit} />
                <span lang={(hit.source === 'transcript' ? meeting.language : meeting.text_language) ?? undefined} className={styles.snippet}>
                  {hit.snippet.map((part, i) => (part.match ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>))}
                </span>
              </button>
            </li>
          )
        })}
      </ul>
      {more > 0 && (
        <p className={styles.moreHits}>
          <span className="num">{more}</span> more {more === 1 ? 'match' : 'matches'} in this meeting
        </p>
      )}
    </section>
  )
}

function HitSource({ hit }: { hit: SearchHit }) {
  return (
    <span className={cx(styles.source, 'num')}>
      <span>{sourceLabel(hit)}</span>
      {hit.start_ms != null && <span>{formatTimestamp(hit.start_ms)}</span>}
      {hit.speaker && <span className={styles.speaker}>{hit.speaker}</span>}
    </span>
  )
}

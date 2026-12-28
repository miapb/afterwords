import { useMemo, useRef, useState, type KeyboardEvent } from 'react'
import type { UseQueryResult } from '@tanstack/react-query'
import type { Job, Meeting, RecordingStatus } from '../../api/types'
import { Button } from '../../components/Button'
import { Icon } from '../../components/Icon'
import { ErrorState, Loading } from '../../components/States'
import { cx } from '../../lib/cx'
import { dayLabel, groupByDay } from '../../lib/dates'
import type { Filters } from '../../lib/filters'
import { isAnswering } from '../../lib/status'
import { useToday } from '../../lib/useToday'
import { usePendingDeletesState } from '../meeting/pendingDeletesContext'
import { MeetingItem } from './MeetingItem'
import { MeetingMenu, type MenuPlace } from './MeetingMenu'
import styles from './MeetingList.module.css'

interface Props {
  meetings: UseQueryResult<Meeting[]>
  archivedCount: number
  onShowArchived: () => void
  filters: Filters
  liveJobs: Map<number, Job>
  queue: readonly Job[] | undefined
  recording: RecordingStatus | undefined
  selectedId: number | null
  onSelect: (id: number) => void
  onDelete: (id: number, title: string) => void
}

export function MeetingList({ meetings, archivedCount, onShowArchived, filters, liveJobs, queue, recording, selectedId, onSelect, onDelete }: Props) {
  const listRef = useRef<HTMLDivElement>(null)
  const title = filters.archived ? 'Archived meetings' : 'All meetings'
  const { pending } = usePendingDeletesState()
  const shown = useMemo(
    () => (meetings.data ?? []).filter((m) => !pending.some((p) => p.id === m.id)),
    [meetings.data, pending],
  )
  const groups = useMemo(() => groupByDay(shown, (m) => new Date(m.started_at)), [shown])
  const now = useToday()
  const updating = meetings.isPlaceholderData
  const filtered = filters.tagId != null || filters.archived
  const [focusedId, setFocusedId] = useState<number | null>(null)
  // Days folded away, until the app starts again.
  const [folded, setFolded] = useState<ReadonlySet<string>>(new Set())
  const [menu, setMenu] = useState<(MenuPlace & { id: number }) | null>(null)
  // As the list has it now. Gone from the list, its menu goes too.
  const menuFor = menu && shown.find((m) => m.id === menu.id)
  const toggleDay = (key: string) => {
    const next = new Set(folded)
    if (!next.delete(key)) next.add(key)
    setFolded(next)
  }
  const open = groups.filter((g) => !folded.has(g.key)).flatMap((g) => g.items)
  // With every day folded away, the first day's heading is the list's Tab stop.
  const tabStop = [focusedId, selectedId].find((id) => id != null && open.some((m) => m.id === id)) ?? open[0]?.id

  // Up, Down, Home and End move between meetings and day headings, like a list in a mail client.
  const onKeyDown = (event: KeyboardEvent) => {
    const items = [...(listRef.current?.querySelectorAll<HTMLButtonElement>('button[data-meeting], button[data-day]') ?? [])].filter(
      (el) => !el.closest('[hidden]'),
    )
    const index = items.findIndex((el) => el === document.activeElement)
    if (index < 0) return
    const target = {
      ArrowDown: Math.min(items.length - 1, index + 1),
      ArrowUp: Math.max(0, index - 1),
      Home: 0,
      End: items.length - 1,
    }[event.key]
    if (target === undefined) return
    event.preventDefault()
    items[target]?.focus()
  }

  return (
    <section className={styles.list} data-side-list aria-labelledby="list-title">
      <h1 id="list-title" className="visually-hidden">
        {title}
      </h1>
      <div className={cx(styles.scroll, updating && styles.updating)} ref={listRef} onKeyDown={onKeyDown} aria-busy={updating}>
        {meetings.isPending && <Loading label="Loading meetings" />}
        {meetings.isError && !meetings.data && (
          <ErrorState title="Meetings could not be loaded" error={meetings.error} onRetry={() => void meetings.refetch()} />
        )}
        {meetings.data && shown.length === 0 && filtered && (
          <p className={styles.empty}>
            {filters.archived && filters.tagId == null ? 'No archived meetings.' : 'No meetings match this filter.'}
          </p>
        )}
        {meetings.data && shown.length === 0 && !filtered && archivedCount > 0 && (
          <div className={styles.empty}>
            <p className={styles.emptyText}>
              {archivedCount === 1 ? '1 archived meeting.' : `${archivedCount} archived meetings.`} Archived meetings are
              not in this list.
            </p>
            <Button size="sm" variant="ghost" onClick={onShowArchived}>
              Show archived meetings
            </Button>
          </div>
        )}
        {groups.map((group) => (
          <section key={group.key} data-day={group.key} className={styles.day} aria-labelledby={`day-${group.key}`}>
            <h2 id={`day-${group.key}`} className={styles.dayHeading}>
              <button
                type="button"
                className={styles.dayButton}
                data-day
                tabIndex={tabStop == null && group === groups[0] ? 0 : -1}
                aria-expanded={!folded.has(group.key)}
                onClick={() => toggleDay(group.key)}
              >
                <span className={cx(styles.dayChevron, folded.has(group.key) && styles.dayChevronFolded)}>
                  <Icon name="chevron" size={12} />
                </span>
                {dayLabel(group.key, now)}
                {folded.has(group.key) && <span className={styles.dayCount}>{group.items.length}</span>}
              </button>
            </h2>
            <ul className={styles.items} hidden={folded.has(group.key)}>
              {group.items.map((meeting) => (
                <li key={meeting.id}>
                  <MeetingItem
                    meeting={meeting}
                    liveJob={liveJobs.get(meeting.id)}
                    recorder={recording?.meeting_id === meeting.id ? recording.state : undefined}
                    selected={meeting.id === selectedId}
                    tabStop={meeting.id === tabStop}
                    onSelect={() => onSelect(meeting.id)}
                    onMenu={(x, y) => setMenu({ id: meeting.id, x, y })}
                    onFocus={() => setFocusedId(meeting.id)}
                  />
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      {menu && menuFor && (
        <MeetingMenu
          key={`${String(menuFor.id)} ${menuFor.started_at}`}
          meeting={menuFor}
          x={menu.x}
          y={menu.y}
          liveJob={liveJobs.get(menuFor.id)}
          answering={isAnswering(queue, menuFor.id)}
          onOpen={() => onSelect(menuFor.id)}
          onDelete={() => onDelete(menuFor.id, menuFor.title)}
          onClose={(focus) => {
            setMenu(null)
            const rows = [...(listRef.current?.querySelectorAll<HTMLElement>('[data-meeting]') ?? [])]
            const at = rows.findIndex((row) => row.dataset.meeting === String(menuFor.id))
            if (focus === 'row') rows[at]?.focus()
            if (focus === 'next') (rows[at + 1] ?? rows[at - 1])?.focus()
          }}
        />
      )}
    </section>
  )
}

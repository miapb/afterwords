import type { UseQueryResult } from '@tanstack/react-query'
import { use, useMemo, type KeyboardEvent, type ReactNode } from 'react'
import { useActionItems, useMeetings, useSeries, useSettings, useTags } from '../../api/queries'
import type { Job, Meeting, RecordingStatus } from '../../api/types'
import { Icon } from '../../components/Icon'
import { Menu, type MenuItem } from '../../components/Menu'
import { NotLoaded } from '../../components/NotLoaded'
import { openCount } from '../../lib/actionItems'
import { APP_NAME } from '../../lib/appName'
import { cx } from '../../lib/cx'
import { filtersToQuery, filterWords, NO_FILTERS, type Filters } from '../../lib/filters'
import { hasRetention } from '../../lib/retention'
import { isDesktop, isPhone } from '../../lib/system'
import type { HitFocus } from '../../lib/search'
import { usePendingDeletesState } from '../meeting/pendingDeletesContext'
import { MeetingList } from '../meetings/MeetingList'
import { SearchResults } from '../search/SearchResults'
import { ModelOffer } from '../engines/ModelOffer'
import { BackupReminder } from '../settings/BackupReminder'
import { SettingsNav } from '../settings/SettingsNav'
import { NOT_ON_PHONE } from '../settings/settingsSections'
import { UpdateReady } from '../updates/UpdateReady'
import { PhoneBack } from '../../phone/PhoneBack'
import { SideTags } from './SideTags'
import styles from './Sidebar.module.css'
import { SIDE_SETTINGS_ID, SIDE_TAGS_ID, SIDEBAR_FOLD_ID, SIDEBAR_ID, SIDEBAR_SHOW_ID, SidebarToggleContext } from './sidebarToggle'

interface Props {
  /** Shown as an overlay; only matters in a narrow window. */
  open: boolean
  /** Being folded away: it slides out before it is taken off the page. */
  leaving?: boolean
  onClose: () => void
  /** Folds the side menu away; null where it is an overlay. */
  onFold: (() => void) | null
  /** Starts a meeting; null while the button stands in the top bar instead. */
  recordButton: ReactNode
  /** The divider that resizes the side menu; null where it is an overlay. */
  handle: ReactNode
  meetingsOpen: boolean
  onOpenMeetings: () => void
  filters: Filters
  onFiltersChange: (filters: Filters) => void
  onOpenSettings: () => void
  /** The settings section shown; null outside Settings. */
  settingsSection: string | null
  onSettingsSection: (id: string) => void
  onLeaveSettings: () => void
  actionItemsOpen: boolean
  decisionsOpen: boolean
  onOpenDecisions: () => void
  standupsOpen: boolean
  onOpenStandups: () => void
  onOpenActionItems: () => void
  /** The search field, while it lives in the side menu: in a narrow window. */
  search: ReactNode
  query: string
  onClearSearch: () => void
  meetings: UseQueryResult<Meeting[]>
  /** Archived meetings, counted only when the list is empty without any filter. */
  archivedCount: number
  liveJobs: Map<number, Job>
  queue: readonly Job[] | undefined
  recording: RecordingStatus | undefined
  selectedId: number | null
  selectedFocus: HitFocus | null
  onOpen: (id: number, focus?: HitFocus | null) => void
  onDelete: (id: number, title: string) => void
}

/** The tags are not there when no meeting has one; the row under them always is. */
const focusSideTags = () => (document.getElementById(SIDE_TAGS_ID) ?? document.getElementById(SIDE_SETTINGS_ID))?.focus()

export function Sidebar(props: Props) {
  const { open, onClose, filters, onFiltersChange, onOpenSettings, query } = props
  const settingsOpen = props.settingsSection != null
  const tags = useTags()
  const searching = query.trim() !== ''
  const archiving = hasRetention(useSettings().data)
  // The list without its tag filter; with no tag chosen this is the list's own request.
  const taggable = useMeetings(filtersToQuery({ ...filters, tagId: null }), !settingsOpen).data
  const { pending } = usePendingDeletesState()
  const tagCounts = useMemo(() => {
    if (!taggable) return null
    const counts = new Map<number, number>()
    for (const meeting of taggable) {
      if (pending.some((p) => p.id === meeting.id)) continue
      for (const tag of meeting.tags) counts.set(tag.id, (counts.get(tag.id) ?? 0) + 1)
    }
    return counts
  }, [taggable, pending])
  const count = props.meetings.data?.length
  const listTitle = searching
    ? 'Search results'
    : filters.archived
      ? 'Archived meetings'
      : filters.tagId != null && count != null
        ? `${count} ${count === 1 ? 'meeting' : 'meetings'}`
        : 'Recent meetings'

  const showArchived = (archived: boolean) => {
    if (filters.archived !== archived) onFiltersChange({ ...filters, archived })
    props.onOpenMeetings()
  }
  // Archived meetings are a list of their own, chosen above the list.
  const shownItems: MenuItem[] = archiving || filters.archived
    ? [
        { key: 'recent', label: 'Recent', checked: !filters.archived, onSelect: () => onFiltersChange({ ...filters, archived: false }) },
        { key: 'archived', label: 'Archived', checked: filters.archived, onSelect: () => onFiltersChange({ ...filters, archived: true }) },
      ]
    : []
  const shownLabel = !searching ? listTitle : filters.archived ? 'Archived' : 'Recent'

  const frame = {
    id: SIDEBAR_ID,
    className: styles.sidebar,
    'data-open': open || undefined,
    'data-leaving': props.leaving ? true : undefined,
    'aria-label': 'Meetings and settings',
    onKeyDown: (event: KeyboardEvent) => {
      if (open && event.key === 'Escape' && !event.defaultPrevented) onClose()
    },
  }

  // Settings take the whole side menu: the way back, then the sections.
  if (props.settingsSection != null)
    return (
      <nav {...frame}>
        <div className={styles.content}>
          <button type="button" className={cx(styles.navRow, styles.backRow, 'press')} onClick={props.onLeaveSettings}>
            <span className={styles.rowLead}>
              <Icon name={isPhone() ? 'previous' : 'back'} size={isPhone() ? 22 : 16} />
              {isPhone() ? 'Home' : 'Back to meetings'}
            </span>
          </button>
          <p className={styles.settingsTitle}>Settings</p>
          <SettingsNav
            current={props.settingsSection}
            absent={[...(archiving ? [] : ['old-meetings']), ...(isPhone() ? NOT_ON_PHONE : [])]}
            onOpen={props.onSettingsSection}
          />
        </div>
        {props.handle}
      </nav>
    )

  return (
    <nav {...frame}>
      <div className={styles.content}>
        {/* The desktop window says the name in its top bar. */}
        {!isDesktop() && !isPhone() && <span className={styles.brand}>{APP_NAME}</span>}

        <div className={styles.startRow}>
          {props.recordButton}
          {props.onFold && (
            <button
              id={SIDEBAR_FOLD_ID}
              type="button"
              className={cx(styles.foldButton, 'press')}
              aria-label="Hide the side menu"
              title="Hide the side menu"
              onClick={props.onFold}
            >
              <Icon name="sidebar" size={18} />
            </button>
          )}
        </div>

        {props.search}

        <div className={styles.nav}>
          <button
            type="button"
            className={cx(styles.navRow, props.meetingsOpen && styles.navRowOn, 'press')}
            aria-current={props.meetingsOpen ? 'page' : undefined}
            onClick={props.onOpenMeetings}
          >
            <span>Meetings</span>
          </button>
          <ActionItemsEntry open={props.actionItemsOpen} onOpen={props.onOpenActionItems} />
          <DecisionLogEntry open={props.decisionsOpen} onOpen={props.onOpenDecisions} />
          <StandupLogEntry open={props.standupsOpen} onOpen={props.onOpenStandups} />
        </div>

        <div className={styles.rule} />

        <div className={styles.listHead}>
          {/* With a choice of lists the title is the button, so it is not said twice. */}
          {(searching || shownItems.length === 0) && <span className={styles.listTitle}>{listTitle}</span>}
          {shownItems.length > 0 && (
            <Menu
              align={searching ? 'end' : 'start'}
              label="Meetings shown"
              buttonLabel={`Meetings shown: ${shownLabel}`}
              buttonClassName={cx(styles.spaceButton, !searching && styles.titleButton)}
              button={
                <>
                  <span>{shownLabel}</span>
                  <Icon name="chevron" size={12} />
                </>
              }
              items={shownItems}
            />
          )}
        </div>

        {searching ? (
          <SearchResults
            q={query}
            query={filtersToQuery(filters)}
            filter={filterWords(filters, tags.data?.find((t) => t.id === filters.tagId)?.name)}
            onSearchAll={() => onFiltersChange(NO_FILTERS)}
            archiving={archiving && !filters.archived}
            selectedId={props.selectedId}
            selectedFocus={props.selectedFocus}
            onOpen={props.onOpen}
            onClear={props.onClearSearch}
          />
        ) : (
          <MeetingList
            meetings={props.meetings}
            archivedCount={props.archivedCount}
            onShowArchived={() => showArchived(true)}
            filters={filters}
            liveJobs={props.liveJobs}
            queue={props.queue}
            recording={props.recording}
            selectedId={props.selectedId}
            onSelect={(id) => props.onOpen(id)}
            onDelete={props.onDelete}
          />
        )}

        <NotLoaded what="The tags" query={tags} focusNext={focusSideTags} className={styles.tagsMissing} />
        {tags.data && tagCounts && (
          <SideTags
            tags={tags.data}
            counts={tagCounts}
            activeId={filters.tagId}
            onPick={(tagId) => onFiltersChange({ ...filters, tagId })}
            searching={searching}
          />
        )}

        <UpdateReady />
        <ModelOffer />
        <BackupReminder />

        <button
          type="button"
          id={SIDE_SETTINGS_ID}
          className={cx(styles.navRow, styles.settingsRow, 'press')}
          onClick={onOpenSettings}
        >
          <span className={styles.rowLead}>
            <Icon name="settings" size={16} />
            Settings
          </span>
        </button>
      </div>
      {props.handle}
    </nav>
  )
}

/** Opens the action items page; the number is the open items. */
function ActionItemsEntry({ open, onOpen }: { open: boolean; onOpen: () => void }) {
  const items = useActionItems({})
  const count = openCount(items.data)
  return (
    <button
      type="button"
      className={cx(styles.navRow, open && styles.navRowOn, 'press')}
      aria-current={open ? 'page' : undefined}
      onClick={onOpen}
    >
      <span>Action items</span>
      {count > 0 && (
        <span className={styles.navCount}>
          {count}
          <span className="visually-hidden"> open</span>
        </span>
      )}
    </button>
  )
}

/** Shown once a meeting series exists; series are made under a meeting's title. */
function DecisionLogEntry({ open, onOpen }: { open: boolean; onOpen: () => void }) {
  const series = useSeries()
  if (!open && !series.data?.length) return null
  return (
    <button
      type="button"
      className={cx(styles.navRow, open && styles.navRowOn, 'press')}
      aria-current={open ? 'page' : undefined}
      onClick={onOpen}
    >
      <span>Decision log</span>
    </button>
  )
}

/** Shown once a series is a standup; that is set where a meeting's series is chosen. */
function StandupLogEntry({ open, onOpen }: { open: boolean; onOpen: () => void }) {
  const series = useSeries()
  if (!open && !series.data?.some((s) => s.kind === 'standup')) return null
  return (
    <button
      type="button"
      className={cx(styles.navRow, open && styles.navRowOn, 'press')}
      aria-current={open ? 'page' : undefined}
      onClick={onOpen}
    >
      <span>Standup log</span>
    </button>
  )
}

export function SidebarButton() {
  const { open, away, show, record } = use(SidebarToggleContext)
  // The desktop window shows its menu button in the title bar instead.
  if (isPhone()) return <PhoneBack />
  if (!away || isDesktop()) return null
  return (
    <span className={styles.away}>
      <button
        id={SIDEBAR_SHOW_ID}
        type="button"
        className={cx(styles.showButton, 'press')}
        aria-label="Show meetings"
        aria-expanded={open}
        aria-controls={away === 'overlay' ? SIDEBAR_ID : undefined}
        onClick={show}
      >
        <Icon name="sidebar" size={17} />
      </button>
      {record}
    </span>
  )
}

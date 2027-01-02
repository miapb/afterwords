import { useId, useMemo, useRef, useState, type CSSProperties } from 'react'
import { useActionItemActions, useActionItems } from '../../api/queries'
import { errorText } from '../../api/errors'
import type { ActionItem } from '../../api/types'
import { meetingsRoute, routeHash } from '../../app/route'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { Icon } from '../../components/Icon'
import { ErrorState, Loading } from '../../components/States'
import {
  filterItems,
  GROUP_TITLES,
  groupItems,
  isOf,
  isUnnamedVoice,
  meetingsOf,
  type MeetingChoice,
  NO_OWNER,
  ownerKey,
  ownerOf,
  ownersOf,
  ownerWithout,
  UNNAMED_VOICES,
  type Group,
  type PersonChoice,
  type StateFilter,
} from '../../lib/actionItems'
import { cx } from '../../lib/cx'
import { isOtherYear } from '../../lib/format'
import { useToday } from '../../lib/useToday'
import controls from '../../styles/controls.module.css'
import { SidebarButton } from '../sidebar/Sidebar'
import { ActionItemRow, MAX_FIELD_CHARS } from './ActionItemRow'
import styles from './ActionItems.module.css'
import { useColumnSizing } from './useColumnSizing'
import { usePeopleToPick } from './usePeopleToPick'
import { useTicks } from './useTicks'

const STATES: { value: StateFilter; label: string }[] = [
  { value: 'open', label: 'Open' },
  { value: 'done', label: 'Done' },
  { value: 'all', label: 'All' },
]

const TITLE_ID = 'action-items-title'
const sameName = (a: string, b: string) => ownerKey(a) === ownerKey(b)
const selectId = (id: number) => `action-item-select-${id}`
const focusTitle = () => document.getElementById(TITLE_ID)?.focus()

/** Action items across meetings. */
export function ActionItemsPage() {
  const items = useActionItems({})
  const [state, setState] = useState<StateFilter>('open')
  const [owner, setOwner] = useState<string | null>(null)
  const [meeting, setMeeting] = useState<number | null>(null)
  const filterKey = `${state}|${owner ?? '*'}|${meeting ?? ''}`
  const ticks = useTicks(filterKey)
  const [announcement, setAnnouncement] = useState('')
  const today = useToday()
  const ownerId = useId()
  const meetingFieldId = useId()

  const all = useMemo(() => items.data ?? [], [items.data])
  const owners = useMemo(() => ownersOf(all), [all])
  // A chosen owner or meeting whose items are all gone stops filtering.
  const shownOwner = owner === null || owner === NO_OWNER || owner === UNNAMED_VOICES || owners.some((o) => sameName(o, owner)) ? owner : null
  const shownMeeting = meeting !== null && all.some((i) => i.meeting_id === meeting) ? meeting : null
  const shown = filterItems(all, state, shownOwner, ticks.doneAs, shownMeeting)
  // Each menu offers only what has items under Open, Done or All and the other menu; the one picked stays.
  const inMeeting = filterItems(all, state, null, ticks.doneAs, shownMeeting)
  const menuOwners = ownersOf(inMeeting)
  const pickedPerson = shownOwner !== null && shownOwner !== NO_OWNER && shownOwner !== UNNAMED_VOICES ? shownOwner : null
  // The menu may spell the name in another way than when it was picked.
  const pickedInMenu = pickedPerson === null ? undefined : menuOwners.find((o) => sameName(o, pickedPerson))
  if (pickedPerson && !pickedInMenu) menuOwners.push(pickedPerson)
  const anyUnnamed = inMeeting.some((i) => i.owners.some(isUnnamedVoice)) || shownOwner === UNNAMED_VOICES
  const anyWithoutOwner = inMeeting.some((i) => !ownerOf(i)) || shownOwner === NO_OWNER
  const ofOwner = new Set(filterItems(all, state, shownOwner, ticks.doneAs))
  const menuMeetings = meetingsOf(all.filter((i) => i.meeting_id === shownMeeting || ofOwner.has(i)), today)
  const peopleFor = usePeopleToPick()
  const groups = groupItems(shown, today, ticks.doneAs)
  // Picking several to delete: null while the list is the usual one.
  const [picked, setPicked] = useState<ReadonlySet<number> | null>(null)
  const sized = useRef<HTMLDivElement>(null)
  const { style, handle } = useColumnSizing(sized)
  // A year needs more room, only when one of the dates has it.
  const withYear = shown.some((i) => isOtherYear(new Date(i.meeting_started_at), today))
  const columnStyle = withYear ? ({ ...style, '--col-day': '96px' } as CSSProperties) : style
  const startPicking = (item: ActionItem) => {
    setPicked(new Set([item.id]))
    // The row is redrawn as one to select, without its menu.
    window.setTimeout(() => document.getElementById(selectId(item.id))?.focus(), 0)
  }
  const pickedItems = picked ? shown.filter((i) => picked.has(i.id)) : []

  return (
    <div className={styles.page}>
      <div className={styles.bar}>
        <SidebarButton />
      </div>
      <div className={styles.scroll}>
        <div ref={sized} style={columnStyle}>
          <h1 id={TITLE_ID} className={styles.pageTitle} tabIndex={-1}>
            Action items
          </h1>
          {picked ? (
            <SelectBar
              shown={shown}
              picked={pickedItems}
              onPick={setPicked}
              onDone={(deleted) => {
                setPicked(null)
                if (deleted > 0) setAnnouncement(`${deleted} ${deleted === 1 ? 'action item' : 'action items'} deleted.`)
                focusTitle()
              }}
            />
          ) : (
            <div className={styles.filters}>
              <div role="group" aria-label="Show" className={styles.states}>
                {STATES.map((s) => (
                  <button
                    key={s.value}
                    type="button"
                    className={cx(styles.stateButton, state === s.value && styles.stateOn, 'press')}
                    aria-pressed={state === s.value}
                    onClick={() => setState(s.value)}
                  >
                    {s.label}
                  </button>
                ))}
              </div>
              {(menuOwners.length > 0 || anyUnnamed || anyWithoutOwner) && (
                <div className={styles.filterField}>
                  <label htmlFor={ownerId}>Owner</label>
                  <select
                    id={ownerId}
                    className={cx(controls.select, styles.filterSelect)}
                    value={pickedInMenu ?? shownOwner ?? '*'}
                    onChange={(e) => setOwner(e.target.value === '*' ? null : e.target.value)}
                  >
                    <option value="*">Everyone</option>
                    {menuOwners.map((o) => (
                      <option key={o} value={o}>
                        {o}
                      </option>
                    ))}
                    {anyUnnamed && <option value={UNNAMED_VOICES}>Unnamed speakers</option>}
                    {anyWithoutOwner && <option value={NO_OWNER}>No owner</option>}
                  </select>
                  {pickedPerson && (
                    <OwnerEdit
                      key={pickedPerson}
                      owner={pickedPerson}
                      items={all.filter((i) => isOf(i, pickedPerson))}
                      others={owners.filter((o) => !sameName(o, pickedPerson))}
                      onDone={(next, changed) => {
                        setOwner(next)
                        setAnnouncement(`${changed} ${changed === 1 ? 'action item' : 'action items'} changed.`)
                      }}
                    />
                  )}
                </div>
              )}
              {menuMeetings.length > 0 && (
                <div className={styles.filterField}>
                  <label htmlFor={meetingFieldId}>Meeting</label>
                  <select
                    id={meetingFieldId}
                    className={cx(controls.select, styles.filterSelect)}
                    value={shownMeeting ?? '*'}
                    onChange={(e) => setMeeting(e.target.value === '*' ? null : Number(e.target.value))}
                  >
                    <option value="*">All meetings</option>
                    {byMonth(menuMeetings).map(([month, meetings]) => (
                      <optgroup key={month} label={month}>
                        {meetings.map((m) => (
                          <option key={m.id} value={m.id}>
                            {m.label}
                          </option>
                        ))}
                      </optgroup>
                    ))}
                  </select>
                </div>
              )}
              {(state !== 'open' || shownOwner !== null || shownMeeting !== null) && (
                <Button
                  size="sm"
                  variant="ghost"
                  className={styles.reset}
                  onClick={() => {
                    setState('open')
                    setOwner(null)
                    setMeeting(null)
                    setAnnouncement('Filters reset.')
                    // The button goes away with the filters.
                    focusTitle()
                  }}
                >
                  Reset filters
                </Button>
              )}
            </div>
          )}

          {ticks.error && (
            <p className={styles.error} role="alert">
              {ticks.error}
            </p>
          )}
          {items.isPending && <Loading label="Loading action items" />}
          {items.isError && <ErrorState title="Action items could not be loaded" error={items.error} onRetry={() => void items.refetch()} />}
          {!picked && groups.length > 0 && (
            <div className={styles.columns}>
              <span>Task</span>
              <span className={styles.columnOwner}>
                {handle('owner', 'Owner')}
                Owner
              </span>
              <span className={styles.columnDue}>
                {handle('due', 'Due')}
                Due
              </span>
              <span className={styles.columnMeeting}>
                {handle('meeting', 'Meeting')}
                Meeting
              </span>
              <span className={styles.columnDay}>Date</span>
            </div>
          )}
          {items.data && groups.length === 0 && <p className={styles.empty}>{emptyText(all, state, shownOwner, shownMeeting !== null)}</p>}
          {picked && (
            <ul className={styles.list} aria-label="Action items to select">
              {shown.map((item) => (
                <li key={item.id}>
                  <label className={styles.selectRow}>
                    <input
                      type="checkbox"
                      id={selectId(item.id)}
                      className={controls.check}
                      aria-label={`Select: ${item.task}`}
                      checked={picked.has(item.id)}
                      onChange={(e) => {
                        const next = new Set(picked)
                        if (e.target.checked) next.add(item.id)
                        else next.delete(item.id)
                        setPicked(next)
                      }}
                    />
                    <span lang={item.meeting_language ?? undefined} className={styles.selectTask}>{item.task}</span>
                    {ownerOf(item) && <span className={styles.selectOwner}>{ownerOf(item)}</span>}
                  </label>
                </li>
              ))}
            </ul>
          )}
          {!picked && groups.map((group) => (
            <GroupView
              key={group.key}
              group={group}
              // On Done, the done items are the list itself.
              collapsible={group.key === 'done' && state !== 'done'}
              today={today}
              peopleFor={peopleFor}
              ticks={ticks}
              onSelect={startPicking}
              onDeleted={() => setAnnouncement('Action item deleted.')}
            />
          ))}
          <div className="visually-hidden" role="status">
            {announcement}
          </div>
        </div>
      </div>
    </div>
  )
}

interface SelectBarProps {
  shown: readonly ActionItem[]
  picked: readonly ActionItem[]
  onPick: (ids: ReadonlySet<number>) => void
  /** Selecting is over; with how many were deleted. */
  onDone: (deleted: number) => void
}

function SelectBar({ shown, picked, onPick, onDone }: SelectBarProps) {
  const { remove } = useActionItemActions()
  const [confirming, setConfirming] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const all = picked.length === shown.length
  const count = `${picked.length} ${picked.length === 1 ? 'action item' : 'action items'}`

  const deletePicked = async () => {
    setDeleting(true)
    setProblem(null)
    const results = await Promise.allSettled(picked.map((item) => remove.mutateAsync(item)))
    const failed = results.find((r) => r.status === 'rejected')
    const deleted = results.length - results.filter((r) => r.status === 'rejected').length
    setDeleting(false)
    setConfirming(false)
    if (failed) setProblem(`${results.length - deleted} could not be deleted: ${errorText(failed.reason)}`)
    else onDone(deleted)
  }

  return (
    <div className={styles.selectBar} role="group" aria-label="Selected action items">
      <span className={`${styles.selectCount} num`} role="status">
        {picked.length} selected
      </span>
      <Button size="sm" variant="ghost" onClick={() => onPick(all ? new Set() : new Set(shown.map((i) => i.id)))}>
        {all ? 'Select none' : 'Select all'}
      </Button>
      <Button size="sm" variant="ghost" onClick={() => onDone(0)}>
        Cancel
      </Button>
      <Button size="sm" variant="dangerText" disabled={picked.length === 0} onClick={() => setConfirming(true)}>
        Delete
      </Button>
      {problem && (
        <p className={styles.error} role="alert">
          {problem}
        </p>
      )}
      <Dialog
        open={confirming}
        title={`Delete ${count}?`}
        onClose={() => setConfirming(false)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setConfirming(false)} autoFocus>
              Cancel
            </Button>
            <Button variant="danger" disabled={deleting} onClick={() => void deletePicked()}>
              {deleting ? 'Deleting…' : 'Delete'}
            </Button>
          </>
        }
      >
        <p>
          {picked.some((item) => item.source === 'summary' && item.in_summary)
            ? 'A new summary can bring some of them back.'
            : 'They cannot be brought back.'}
        </p>
      </Dialog>
    </div>
  )
}

interface OwnerEditProps {
  owner: string
  /** Every item of this owner, open and done. */
  items: readonly ActionItem[]
  others: readonly string[]
  /** With the owner to show next, null for everyone, and how many items changed. */
  onDone: (next: string | null, changed: number) => void
}

/** Renames an owner on all their items, or takes them off. */
function OwnerEdit({ owner, items, others, onDone }: OwnerEditProps) {
  const { update } = useActionItemActions()
  const [open, setOpen] = useState(false)
  const [name, setName] = useState(owner)
  const [saving, setSaving] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const listId = useId()
  const fieldId = useId()
  const count = `${items.length} ${items.length === 1 ? 'action item' : 'action items'}`
  const next = name.trim()

  const apply = async (to: string | null) => {
    setSaving(true)
    setProblem(null)
    const results = await Promise.allSettled(items.map((item) => update.mutateAsync({ item, patch: { owner: ownerWithout(item, owner, to) } })))
    const failed = results.filter((r): r is PromiseRejectedResult => r.status === 'rejected')
    setSaving(false)
    if (failed[0]) {
      setProblem(`${failed.length} of ${results.length} could not be changed: ${errorText(failed[0].reason)}`)
      return
    }
    setOpen(false)
    onDone(to, results.length)
  }

  return (
    <>
      <Button
        size="sm"
        variant="ghost"
        icon="edit"
        onClick={() => {
          // A cancelled try leaves nothing behind.
          setName(owner)
          setProblem(null)
          setOpen(true)
        }}
      >
        {`Rename or remove ${owner}`}
      </Button>
      <Dialog
        open={open}
        title={`${owner} on ${count}`}
        onClose={() => setOpen(false)}
        actions={
          <>
            <Button variant="dangerText" disabled={saving} onClick={() => void apply(null)}>
              Remove from all
            </Button>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button variant="primary" disabled={saving || !next || next === owner} onClick={() => void apply(next)}>
              {saving ? 'Saving…' : 'Rename'}
            </Button>
          </>
        }
      >
        <label htmlFor={fieldId}>New name</label>
        <input
          id={fieldId}
          className={controls.input}
          value={name}
          list={listId}
          maxLength={MAX_FIELD_CHARS}
          autoFocus
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && next && next !== owner && !saving) void apply(next)
          }}
        />
        <datalist id={listId}>
          {others.map((o) => (
            <option key={o} value={o} />
          ))}
        </datalist>
        <p>Pick another owner to merge them. Remove takes the owner off these items and keeps the items.</p>
        {problem && <p role="alert">{problem}</p>}
      </Dialog>
    </>
  )
}

function emptyText(all: readonly ActionItem[], state: StateFilter, owner: string | null, inMeeting: boolean): string {
  if (all.length === 0) {
    return `No action items yet. They are taken from each meeting's summary, and you can add your own on a meeting's page.`
  }
  const who = owner === null ? '' : owner === NO_OWNER ? ' without an owner' : owner === UNNAMED_VOICES ? ' for unnamed speakers' : ` for ${owner}`
  const where = inMeeting ? ' from this meeting' : ''
  if (state === 'open') return `Nothing open${who}${where}. Everything is done.`
  if (state === 'done') return `Nothing done${who}${where} yet.`
  return `No action items${who}${where}.`
}

interface GroupProps {
  group: Group
  collapsible: boolean
  today: Date
  peopleFor: (meetingId: number) => PersonChoice[]
  ticks: ReturnType<typeof useTicks>
  /** Starts selecting several items to delete, with this one selected. */
  onSelect: (item: ActionItem) => void
  onDeleted: () => void
}

function GroupView({ group, collapsible, today, peopleFor, ticks, onSelect, onDeleted }: GroupProps) {
  const [open, setOpen] = useState(false)
  const headingId = useId()
  const listId = useId()
  const title = GROUP_TITLES[group.key]
  const expanded = !collapsible || open

  return (
    <section className={styles.group} aria-labelledby={headingId}>
      <h2 id={headingId} className={styles.groupTitle} tabIndex={-1}>
        {collapsible ? (
          <button
            type="button"
            className={cx(styles.doneToggle, 'press')}
            aria-expanded={open}
            aria-controls={listId}
            onClick={() => setOpen(!open)}
          >
            <span className={cx(styles.chevron, open && styles.chevronOpen)} aria-hidden="true">
              <Icon name="chevron" size={12} />
            </span>
            {title}
            <span className={styles.count}>{group.items.length}</span>
          </button>
        ) : (
          <>
            {title}
            <span className={styles.count}>{group.items.length}</span>
          </>
        )}
      </h2>
      {expanded && (
        <ul id={listId} className={styles.list}>
          {group.items.map((item) => (
            <li key={item.id}>
              <ItemRow
                item={item}
                today={today}
                people={peopleFor(item.meeting_id)}
                ticks={ticks}
                onSelect={() => onSelect(item)}
                onDeleted={() => {
                  onDeleted()
                  // The group is gone with its last item; the page title is always there.
                  window.setTimeout(() => {
                    const heading = document.getElementById(headingId)
                    if (heading) heading.focus()
                    else focusTitle()
                  }, 0)
                }}
              />
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function ItemRow({ item, today, people, ticks, onSelect, onDeleted }: { item: ActionItem; today: Date; people: readonly PersonChoice[]; ticks: ReturnType<typeof useTicks>; onSelect: () => void; onDeleted: () => void }) {
  const { update, remove } = useActionItemActions()
  return (
    <ActionItemRow
      item={item}
      done={item.done}
      today={today}
      showMeeting
      people={people}
      onTick={(done) => ticks.tick(item, done)}
      onSave={(patch) => update.mutateAsync({ item, patch })}
      onSelect={onSelect}
      onDelete={() => remove.mutateAsync(item).then(onDeleted)}
      focusInstead={focusTitle}
      onOpenLine={(line) => {
        window.location.hash = routeHash(meetingsRoute(item.meeting_id, '', { tab: 'transcript', line }))
      }}
    />
  )
}

/** Newest first already, so the months are too. */
function byMonth(meetings: readonly MeetingChoice[]): [string, MeetingChoice[]][] {
  const name = new Intl.DateTimeFormat(undefined, { month: 'long', year: 'numeric' })
  const months = new Map<string, MeetingChoice[]>()
  for (const m of meetings) {
    const month = name.format(new Date(m.startedAt))
    months.set(month, [...(months.get(month) ?? []), m])
  }
  return [...months]
}

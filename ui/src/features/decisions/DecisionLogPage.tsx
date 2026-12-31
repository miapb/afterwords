import { useCallback, useId, useRef, useState } from 'react'
import { errorText } from '../../api/errors'
import {
  useDecisionLogText,
  useExportDecisionLog,
  useExportFolders,
  useLogVersionActions,
  useRecordDecisionByHand,
  useSeries,
  useSeriesDecisions,
} from '../../api/queries'
import type { Decision, DecisionKind, DecisionVersion, Series } from '../../api/types'
import { Button } from '../../components/Button'
import button from '../../components/Button.module.css'
import { Dialog } from '../../components/Dialog'
import floating from '../../components/Floating.module.css'
import { Icon } from '../../components/Icon'
import { Menu, type MenuItem } from '../../components/Menu'
import { Popover } from '../../components/Popover'
import { ErrorState, Loading } from '../../components/States'
import { cx } from '../../lib/cx'
import { parseDayKey } from '../../lib/dates'
import { LOG_CONTENTS, readLogContents, saveLogContents, type LogContents } from '../../lib/exportContents'
import { chooseSaveFolder } from '../../lib/saveFolder'
import { useOutcome, type Done } from '../../lib/useOutcome'
import controls from '../../styles/controls.module.css'
import { ExportForm } from '../meeting/ExportForm'
import { PrintSheet } from '../meeting/PrintSheet'
import { SidebarButton } from '../sidebar/Sidebar'
import { isPhone } from '../../lib/system'
import styles from './Decisions.module.css'
import { DecisionForm, TextEditor } from './DecisionsBlock'

const KIND_WORDS: Record<DecisionKind, string> = { agreed: 'Agreed', changed: 'Changed', dropped: 'Dropped' }

const KINDS = ['agreed', 'changed', 'dropped'] as const
const VIEWS = [
  { value: 'decision', label: 'By decision' },
  { value: 'meeting', label: 'By meeting' },
] as const
type View = (typeof VIEWS)[number]['value']
type VersionActions = ReturnType<typeof useLogVersionActions>

const dayText = (day: string) =>
  parseDayKey(day)?.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) ?? day
const count = (n: number, one: string, many = `${one}s`) => `${String(n)} ${n === 1 ? one : many}`

interface Props {
  /** From the address; without one, or with one that is gone, the first series shows. */
  seriesId: number | null
  onSeries: (id: number) => void
}

/** The log of one series: each decision with its history, or meeting by meeting. */
export function DecisionLogPage({ seriesId, onSeries }: Props) {
  const series = useSeries()
  const [view, setView] = useState<View>('decision')
  const all = series.data ?? []
  const shown = all.find((s) => s.id === seriesId) ?? all[0]

  return (
    <div className={styles.page}>
      <div className={styles.bar}>
        <SidebarButton />
      </div>
      <div className={styles.scroll}>
        <div className={styles.reading}>
          {!shown && <h1 className={styles.pageTitle}>Decision log</h1>}
          {series.isPending && <Loading label="Loading the decision log" />}
          {series.isError && <ErrorState title="The decision log could not be loaded" error={series.error} onRetry={() => void series.refetch()} />}
          {series.data && !shown && (
            <p className={styles.muted}>No series yet. Put a meeting in a series with Series under its title.</p>
          )}
          {shown && <SeriesLog key={shown.id} shown={shown} all={all} onSeries={onSeries} view={view} onView={setView} />}
        </div>
      </div>
    </div>
  )
}

interface SeriesLogProps {
  shown: Series
  all: readonly Series[]
  onSeries: (id: number) => void
  view: View
  onView: (view: View) => void
}

function SeriesLog({ shown, all, onSeries, view, onView }: SeriesLogProps) {
  const log = useSeriesDecisions(shown.id)
  const record = useRecordDecisionByHand(shown.id)
  const actions = useLogVersionActions()
  const [adding, setAdding] = useState(false)
  const [deleting, setDeleting] = useState<Decision | null>(null)
  const { said, done } = useOutcome()
  const title = useRef<HTMLHeadingElement>(null)
  const cards = useRef<HTMLUListElement>(null)
  const addButton = useRef<HTMLButtonElement>(null)
  /** The decision itself, or the one that took its place, or the title when there is none. */
  const cardOf = (id: number) => {
    const index = byNumber.findIndex((d) => d.id === id)
    return () => {
      const heads = [...(cards.current?.querySelectorAll<HTMLElement>('[data-decision]') ?? [])]
      return heads.find((h) => h.dataset.decision === String(id)) ?? heads[Math.min(index, heads.length - 1)] ?? title.current
    }
  }
  const decisions = log.data ?? []
  const byNumber = [...decisions].sort((a, b) => a.number - b.number)
  const versions = decisions.flatMap((d) => d.versions).sort((a, b) => a.number - b.number || a.id - b.id)
  const meetings = new Set(versions.map((v) => v.meeting_id).filter((id) => id != null))
  const error = actions.setKind.error ?? actions.setText.error ?? actions.remove.error ?? actions.removeDecision.error

  return (
    <>
      <header className={styles.head}>
        <div className={styles.headText}>
          <p className={styles.muted}>Decision log</p>
          <h1 ref={title} className={styles.pageTitle} tabIndex={-1}>
            {shown.name}
          </h1>
          {log.data && (
            <p className={styles.muted}>
              {[
                count(decisions.length, 'decision'),
                `${String(decisions.filter((d) => d.status !== 'dropped' && d.versions.some((v) => v.kind === 'changed')).length)} changed`,
                `${String(decisions.filter((d) => d.status === 'dropped').length)} dropped`,
                count(meetings.size, 'meeting'),
              ].join(' · ')}
            </p>
          )}
        </div>
        <div className={styles.headActions}>
          {all.length > 1 && (
            <select
              aria-label="Series"
              className={`${controls.select} ${styles.seriesSelect}`}
              value={shown.id}
              onChange={(e) => onSeries(Number(e.target.value))}
            >
              {all.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          )}
          <div role="group" aria-label="Show" className={styles.views}>
            {VIEWS.map((v) => (
              <button
                key={v.value}
                type="button"
                className={cx(styles.viewButton, view === v.value && styles.viewOn, 'press')}
                aria-pressed={view === v.value}
                onClick={() => onView(v.value)}
              >
                {v.label}
              </button>
            ))}
          </div>
          {!isPhone() && <ExportLog seriesId={shown.id} />}
          <Button ref={addButton} variant="primary" disabled={adding} onClick={() => setAdding(true)}>
            <Icon name="plus" size={14} /> Add decision
          </Button>
        </div>
      </header>
      {adding && (
        <div className={styles.addByHand}>
          <DecisionForm
            withDay
            decisions={decisions}
            busy={record.isPending}
            onCancel={() => {
              setAdding(false)
              done('', () => addButton.current)
            }}
            onRecord={(body) =>
              record.mutate(body, {
                onSuccess: () => {
                  setAdding(false)
                  done(`Added to the log: ${body.text}`, () => addButton.current)
                },
              })
            }
          />
          {record.error && (
            <p className={styles.error} role="alert">
              Not saved: {errorText(record.error)}
            </p>
          )}
        </div>
      )}
      {error && (
        <p className={styles.error} role="alert">
          Not changed: {errorText(error)}
        </p>
      )}
      {log.isPending && <Loading label="Loading the decisions" />}
      {log.isError && <ErrorState title="The decisions could not be loaded" error={log.error} onRetry={() => void log.refetch()} />}
      {log.data && decisions.length === 0 && (
        <p className={styles.muted}>Nothing in the log yet. New meetings in this series add their decisions when they are processed. You can also add one here, or from a meeting&apos;s Decisions tab.</p>
      )}
      {decisions.length > 0 &&
        (view === 'decision' ? (
          <ul ref={cards} className={styles.cards}>
            {byNumber.map((d) => (
              <DecisionCard key={d.id} decision={d} actions={actions} done={done} onRemoved={cardOf(d.id)} onDelete={() => setDeleting(d)} />
            ))}
          </ul>
        ) : (
          <Timeline decisions={decisions} versions={versions} actions={actions} done={done} onRemoved={() => title.current} />
        ))}
      <Dialog
        open={deleting !== null}
        title={deleting ? `Delete D-${String(deleting.number)}?` : 'Delete?'}
        onClose={() => setDeleting(null)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setDeleting(null)} autoFocus>
              Cancel
            </Button>
            <Button
              variant="danger"
              busy={actions.removeDecision.isPending}
              onClick={() => {
                actions.setKind.reset()
                actions.remove.reset()
                if (!deleting) return
                const next = cardOf(deleting.id)
                actions.removeDecision.mutate(deleting.id, {
                  onSuccess: () => {
                    // Closed first, as it holds the focus until then.
                    setDeleting(null)
                    done(`Deleted D-${String(deleting.number)}`, next)
                  },
                  onError: () => setDeleting(null),
                })
              }}
            >
              Delete
            </Button>
          </>
        }
      >
        <p>Its whole history goes too, and cannot be brought back.</p>
      </Dialog>
      <span className="visually-hidden" role="status">
        {said}
      </span>
    </>
  )
}

/** The oldest version of a decision is where it was agreed, so only the later ones can be corrected. */
const firstIds = (decisions: readonly Decision[]) => new Set(decisions.map((d) => d.versions.at(-1)?.id))

interface Outcomes {
  done: Done
  /** Where the keyboard goes on when a line has left the log. */
  onRemoved: () => HTMLElement | null | undefined
}

/** One decision as it stands now, with the meetings that agreed, changed or dropped it underneath. */
function DecisionCard({ decision, actions, done, onRemoved, onDelete }: Outcomes & { decision: Decision; actions: VersionActions; onDelete: () => void }) {
  const [open, setOpen] = useState(false)
  const [editing, setEditing] = useState(false)
  const editButton = useRef<HTMLButtonElement>(null)
  const closeEditor = (said: string) => {
    setEditing(false)
    done(said, () => editButton.current)
  }
  const historyId = useId()
  const latest = decision.versions[0]
  const first = decision.versions.at(-1)
  if (!latest || !first) return null
  const changes = decision.versions.filter((v) => v.kind === 'changed').length
  const dropped = decision.status === 'dropped'
  const state = dropped ? 'Dropped' : changes > 0 ? `Changed ${count(changes, 'time')}` : 'Stands'
  const meta = [
    latest === first ? `Agreed ${dayText(first.decided_on)}` : `Latest ${dayText(latest.decided_on)} · first agreed ${dayText(first.decided_on)}`,
    ...(decision.versions.every((v) => v.meeting_id == null) ? ['added by hand'] : []),
  ].join(' · ')

  return (
    <li className={styles.card} data-dropped={dropped ? '' : undefined}>
      <button
        type="button"
        className={cx(styles.cardHead, 'press')}
        data-decision={decision.id}
        aria-expanded={open}
        aria-controls={open ? historyId : undefined}
        onClick={() => setOpen(!open)}
      >
        <span className={styles.number}>D-{decision.number}</span>
        <span className={styles.cardBody}>
          <span lang={latest.meeting_language ?? undefined} className={styles.cardText}>{latest.text}</span>
          <span className={styles.cardMeta}>
            <span className={styles.pill} data-kind={dropped ? 'dropped' : changes > 0 ? 'changed' : 'agreed'}>
              {state}
            </span>
            <span className={styles.muted}>{meta}</span>
          </span>
        </span>
        <span className={styles.cardChevron} data-open={open ? '' : undefined}>
          <Icon name="chevron" size={16} />
        </span>
      </button>
      {/* At the top right, but read after the decision they belong to. */}
      <div className={styles.cardDelete}>
        <Button ref={editButton} icon="edit" variant="ghost" size="sm" disabled={editing} onClick={() => setEditing(true)}>
          {`Edit D-${String(decision.number)}`}
        </Button>
        <Button icon="trash" variant="ghost" size="sm" onClick={onDelete}>
          {`Delete D-${String(decision.number)}`}
        </Button>
      </div>
      {editing && (
        <div className={styles.cardEdit}>
          <TextEditor
            text={latest.text}
            busy={actions.setText.isPending}
            onCancel={() => closeEditor('')}
            onSave={(text) =>
              actions.setText.mutate({ id: latest.id, meetingId: latest.meeting_id ?? null, text }, { onSuccess: () => closeEditor(`Saved: ${text}`) })
            }
          />
        </div>
      )}
      {open && (
        <ol id={historyId} className={styles.history} aria-label={`History of D-${String(decision.number)}`}>
          {decision.versions.map((v, i, all) => (
            <li key={v.id} className={styles.step} data-latest={v === latest ? '' : undefined}>
              <div className={styles.stepHead}>
                <span className={styles.stepDay}>{dayText(v.decided_on)}</span>
                <KindMenu version={v} first={v === first} alone={decision.versions.length === 1} actions={actions} done={done} onRemoved={onRemoved} />
                {v === latest && decision.versions.length > 1 && <span className={styles.muted}>latest</span>}
              </div>
              <p className={styles.entryText}>
                <span lang={v.meeting_language ?? undefined}>{v.text}</span>
                {v.person && <span className={styles.muted}> ({v.person})</span>}
              </p>
              {/* The source once, on the newest line it is true for. */}
              {(i === 0 || sourceOf(all[i - 1]) !== sourceOf(v)) && <VersionSource version={v} />}
            </li>
          ))}
        </ol>
      )}
    </li>
  )
}

const sourceOf = (v: DecisionVersion | undefined) => v?.meeting_id ?? null

function VersionSource({ version }: { version: DecisionVersion }) {
  if (version.meeting_id == null) return <span className={styles.logLink}>Added by hand</span>
  return (
    <a className={styles.logLink} href={`#/meetings/${String(version.meeting_id)}?tab=decisions`}>
      {version.meeting_title ? <span lang={version.meeting_language ?? undefined}>{version.meeting_title}</span> : 'Open meeting'}
    </a>
  )
}

interface KindMenuProps extends Outcomes {
  version: DecisionVersion
  /** Where the decision was agreed: it stays agreed, and stays while later lines build on it. */
  first: boolean
  alone: boolean
  actions: VersionActions
}

/** The kind of one line as a menu, to correct it or take the line out of the log. */
function KindMenu({ version, first, alone, actions, done, onRemoved }: KindMenuProps) {
  const to = { id: version.id, meetingId: version.meeting_id ?? null }
  const busy = actions.setKind.isPending || actions.remove.isPending
  const items: MenuItem[] = [
    ...KINDS.map((kind) => ({
      key: kind,
      group: 'This line',
      label: KIND_WORDS[kind],
      checked: version.kind === kind,
      disabled: busy || (first && kind !== 'agreed'),
      onSelect: () => {
        actions.remove.reset()
        if (kind !== version.kind) actions.setKind.mutate({ ...to, kind }, { onSuccess: () => done(`${KIND_WORDS[kind]}: ${version.text}`, onRemoved) })
      },
    })),
    {
      key: 'remove',
      label: 'Remove from the log',
      danger: true,
      disabled: busy || (first && !alone),
      onSelect: () => {
        actions.setKind.reset()
        actions.remove.mutate(to, { onSuccess: () => done(`Removed from the log: ${version.text}`, onRemoved) })
      },
    },
  ]
  return (
    <Menu
      label={`D-${String(version.number)}, ${dayText(version.decided_on)}`}
      buttonLabel={`${KIND_WORDS[version.kind]}: change D-${String(version.number)}, ${dayText(version.decided_on)}`}
      buttonClassName={styles.pillButton}
      button={
        <span className={styles.pill} data-kind={version.kind}>
          {KIND_WORDS[version.kind]}
          <Icon name="chevron" size={12} />
        </span>
      }
      items={items}
    />
  )
}

interface TimelineProps extends Outcomes {
  decisions: readonly Decision[]
  versions: DecisionVersion[]
  actions: VersionActions
}

/** The same log meeting by meeting, newest first. */
function Timeline({ decisions, versions, actions, done, onRemoved }: TimelineProps) {
  const newest = new Set(decisions.map((d) => d.versions[0]?.id))
  const first = firstIds(decisions)
  const later = new Set(decisions.filter((d) => d.versions.length > 1).map((d) => d.id))
  const days = [...new Set(versions.map((v) => v.decided_on))].sort().reverse()
  const list = useRef<HTMLOListElement>(null)
  const order = days.flatMap((day) => versions.filter((v) => v.decided_on === day).map((v) => v.id))
  /** The menu of the line that took the place of a removed one. */
  const placeOf = (id: number) => () => {
    const menus = list.current?.querySelectorAll<HTMLElement>('[data-entry] button') ?? []
    return menus[Math.min(order.indexOf(id), menus.length - 1)] ?? onRemoved()
  }
  return (
    <ol ref={list} className={styles.timeline}>
      {days.map((day) => (
        <Day key={day} day={day} versions={versions.filter((v) => v.decided_on === day)} newest={newest} first={first} later={later} actions={actions} done={done} placeOf={placeOf} />
      ))}
    </ol>
  )
}

interface DayProps {
  done: Done
  placeOf: (versionId: number) => Outcomes['onRemoved']
  day: string
  versions: DecisionVersion[]
  newest: Set<number | undefined>
  first: Set<number | undefined>
  /** Decisions with more than one line. */
  later: Set<number>
  actions: VersionActions
}

/** One meeting day on the timeline. A line a later meeting changed or dropped is dimmed. */
function Day({ day, versions, newest, first, later, actions, done, placeOf }: DayProps) {
  const headingId = useId()
  const meetings = [...new Set(versions.map((v) => v.meeting_id).filter((id) => id != null))]
  return (
    <li className={styles.day} aria-labelledby={headingId}>
      <h2 id={headingId} className={styles.dayTitle}>
        {dayText(day)}
        {meetings.length === 1 && versions.every((v) => v.meeting_id != null) && (
          <a className={styles.logLink} href={`#/meetings/${String(meetings[0])}`}>
            {versions[0]?.meeting_title ? <span lang={versions[0].meeting_language ?? undefined}>{versions[0].meeting_title}</span> : 'Open meeting'}
          </a>
        )}
      </h2>
      <ul className={styles.entries}>
        {versions.map((v) => (
          <li key={v.id} className={styles.entry} data-entry data-replaced={newest.has(v.id) ? undefined : ''}>
            <span className={styles.number}>D-{v.number}</span>
            <KindMenu version={v} first={first.has(v.id)} alone={!later.has(v.decision_id)} actions={actions} done={done} onRemoved={placeOf(v.id)} />
            <p className={styles.entryText}>
              <span lang={v.meeting_language ?? undefined}>{v.text}</span>
              {v.person && <span className={styles.muted}> ({v.person})</span>}
              {!newest.has(v.id) && <span className={styles.replaced}>Replaced later</span>}
            </p>
          </li>
        ))}
      </ul>
    </li>
  )
}

const LOG_TARGETS = [
  { value: 'markdown', label: 'Markdown file' },
  { value: 'word', label: 'Word file' },
  { value: 'print', label: 'Print or PDF' },
]

/** Writes one document for people without the app, or prints it; nothing is sent anywhere. */
function ExportLog({ seriesId }: { seriesId: number }) {
  const exportLog = useExportDecisionLog(seriesId)
  const logText = useDecisionLogText(seriesId)
  const folders = useExportFolders()
  const [open, setOpen] = useState(false)
  const [contents, setContents] = useState(readLogContents)
  const [printing, setPrinting] = useState<{ id: number; text: string } | null>(null)
  const printed = useCallback(() => setPrinting(null), [])
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const busy = exportLog.isPending || logText.isPending
  const error = exportLog.error ?? logText.error
  const close = () => {
    setOpen(false)
    trigger.current?.focus()
  }
  const run = (chosen: LogContents, target: string) => {
    const showPeople = chosen === 'people'
    // Only the latest export's answer shows, not an error from the one before it.
    exportLog.reset()
    logText.reset()
    if (target === 'print') {
      logText.mutate(showPeople, { onSuccess: (r) => setPrinting((now) => ({ id: (now?.id ?? 0) + 1, text: r.text })) })
      return
    }
    void chooseSaveFolder(folders.data?.export_dir).then((folder) => {
      if (folder !== null) exportLog.mutate({ format: target === 'word' ? 'word' : 'markdown', showPeople, folder })
    })
  }
  return (
    <div className={styles.exportMenu}>
      <div className={floating.anchor} ref={anchor}>
        <button
          ref={trigger}
          type="button"
          className={`${button.button} ${button.secondary}`}
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          Export
        </button>
        {open && (
          <Popover label="Export" anchor={anchor} trigger={trigger} align="end" onClose={() => setOpen(false)}>
            <ExportForm
              contents={contents}
              contentChoices={LOG_CONTENTS}
              targets={LOG_TARGETS.map((t) => ({ ...t, disabled: busy }))}
              targetKey="meetingnotes.logExportTarget"
              onCancel={close}
              onExport={(chosen, target) => {
                close()
                setContents(chosen)
                saveLogContents(chosen)
                run(chosen, target)
              }}
            />
          </Popover>
        )}
      </div>
      <p className={styles.saved} role="status">
        {exportLog.data ? `Saved: ${exportLog.data.path}` : ''}
      </p>
      {error && (
        <p className={styles.error} role="alert">
          Not exported: {errorText(error)}
        </p>
      )}
      {printing && <PrintSheet key={printing.id} text={printing.text} onDone={printed} />}
    </div>
  )
}

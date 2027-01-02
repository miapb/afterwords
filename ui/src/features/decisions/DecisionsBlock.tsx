import { useId, useRef, useState, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useDecisionActions, useLogVersionActions, useMeetingDecisions, useSeriesDecisions } from '../../api/queries'
import type { Decision, DecisionKind, DecisionVersion, FoundDecision, Meeting, RecordDecision } from '../../api/types'
import { Button } from '../../components/Button'
import button from '../../components/Button.module.css'
import { Icon } from '../../components/Icon'
import { ErrorState } from '../../components/States'
import { cx } from '../../lib/cx'
import { dayKey } from '../../lib/dates'
import { useOutcome, type Done } from '../../lib/useOutcome'
import { doubtsOf } from '../../lib/whereSaid'
import controls from '../../styles/controls.module.css'
import { Doubts, SaidPlaces } from '../meeting/WhereSaid'
import styles from './Decisions.module.css'
import { SERIES_ROW_ID } from './SeriesPicker'

const KIND_WORDS: Record<DecisionKind, string> = { agreed: 'Agreed', changed: 'Changed', dropped: 'Dropped' }
const LOOKS = { same: 'the same as', changed: 'like a change to', dropped: 'like it drops' } as const
const OUTCOME_WORDS = { same: 'Same as before', ignored: 'Not a decision' } as const

const decisionName = (d: Pick<Decision, 'number' | 'title'>) => `D-${String(d.number)} ${d.title}`

/** What the meeting decided, confirmed line by line into the decision log of its series. */
export function DecisionsBlock({ meeting, onOpenLine }: { meeting: Meeting; onOpenLine: (segmentId: number) => void }) {
  const view = useMeetingDecisions(meeting.id)
  const log = useSeriesDecisions(meeting.series_id ?? null)
  const { record, setAside, remove } = useDecisionActions(meeting.id)
  const { setText } = useLogVersionActions()
  const [adding, setAdding] = useState(false)
  const headingId = useId()
  const { said, done } = useOutcome()
  const block = useRef<HTMLElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const addButton = useRef<HTMLButtonElement>(null)
  // The line that took the place of the one that left its list, or the heading when the list is empty.
  const nextIn = (list: 'found' | 'recorded', index: number) => () => {
    const lines = block.current?.querySelectorAll<HTMLElement>(`[data-line="${list}"]`) ?? []
    return lines[Math.min(index, lines.length - 1)] ?? heading.current
  }
  const decisions = log.data ?? []
  const inSeries = meeting.series_id != null
  const problem = record.error ?? setAside.error ?? remove.error ?? setText.error
  const busy = record.isPending || setAside.isPending || remove.isPending || setText.isPending
  // A line that is in the log is shown there only, with its number and its wording of today.
  const waiting = view.data?.found.filter((line) => !line.outcome) ?? []
  const leftOut = view.data?.found.flatMap((line) => (line.outcome && line.outcome !== 'recorded' ? [{ ...line, outcome: line.outcome }] : [])) ?? []
  const failed = inSeries ? (view.error ?? log.error) : null
  const chooseSeries = () => {
    const trigger = document.querySelector<HTMLButtonElement>(`#${SERIES_ROW_ID} button`)
    trigger?.scrollIntoView({ block: 'center' })
    trigger?.click()
  }

  return (
    <section ref={block} className={styles.section} aria-labelledby={headingId}>
      <div className={styles.blockHead}>
        <h2 ref={heading} id={headingId} className={styles.title} tabIndex={-1}>
          Decisions
        </h2>
        {inSeries && (
          <div className={styles.rowActions}>
            <a className={cx(button.button, button.secondary)} href={`#/decisions/${String(meeting.series_id)}`}>
              Decision log
            </a>
            <Button ref={addButton} variant="primary" disabled={adding} onClick={() => setAdding(true)}>
              <Icon name="plus" size={14} /> Add decision
            </Button>
          </div>
        )}
      </div>
      {!inSeries && <p className={styles.callout}>Choose a series under the title to keep a log of what its meetings decide, change and drop.</p>}
      {failed ? (
        <ErrorState
          title="The decisions could not be loaded"
          error={failed}
          onRetry={() => {
            void view.refetch()
            void log.refetch()
          }}
        />
      ) : (
        view.data && (
          <>
            {adding && (
              <div className={styles.addByHand}>
                <DecisionForm
                  decisions={decisions}
                  busy={busy}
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
              </div>
            )}
            {waiting.length > 0 && (
              <>
                <h3 className={styles.subTitle}>Found in the {meeting.recorded ? 'summary' : 'combined summary'}</h3>
                <ul className={styles.cards}>
                  {waiting.map((line, i) => (
                    <li key={line.key} className={styles.card}>
                      <FoundLine
                        line={line}
                        language={meeting.text_language ?? null}
                        decisions={decisions}
                        busy={busy}
                        onRecord={
                          inSeries
                            ? (body) =>
                                record.mutate(
                                  { ...body, candidate_key: line.key },
                                  { onSuccess: () => done(`Added to the log: ${line.text}`, nextIn('found', i)) },
                                )
                            : chooseSeries
                        }
                        withAbout={inSeries}
                        onOpenLine={onOpenLine}
                        onSetAside={(outcome) =>
                          setAside.mutate(
                            { key: line.key, outcome },
                            { onSuccess: () => done(`${OUTCOME_WORDS[outcome]}: ${line.text}`, nextIn('found', i)) },
                          )
                        }
                      />
                    </li>
                  ))}
                </ul>
              </>
            )}
            {(inSeries || view.data.recorded.length > 0) && (
              <>
                <h3 className={styles.subTitle}>In the log from this meeting</h3>
                {view.data.recorded.length === 0 ? (
                  <p className={styles.callout}>Nothing yet. New decisions go in by themselves after a summary; changes wait for you.</p>
                ) : (
                  <ul className={styles.cards}>
                    {view.data.recorded.map((version, i) => (
                      <li key={version.id} className={styles.card}>
                        <Recorded
                          version={version}
                          elsewhere={version.series_id !== meeting.series_id}
                          onOpenLine={onOpenLine}
                          busy={busy}
                          onRemove={() =>
                            remove.mutate(version.id, {
                              onSuccess: () => done(`Removed from the log: ${version.text}`, nextIn('recorded', i)),
                            })
                          }
                          onText={(text, saved) => setText.mutate({ id: version.id, meetingId: meeting.id, text }, { onSuccess: saved })}
                          done={done}
                        />
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
            {leftOut.length > 0 && (
              <>
                <h3 className={styles.subTitle}>Not added to the log</h3>
                <ul className={styles.cards}>
                  {leftOut.map((line) => (
                    <li key={line.key} className={cx(styles.card, styles.leftOut)}>
                      <p lang={meeting.text_language ?? undefined} className={styles.text}>{line.text}</p>
                      <div className={styles.actions}>
                        <span className={styles.pill} data-kind="dropped">
                          {OUTCOME_WORDS[line.outcome]}
                        </span>
                        <Button
                          size="sm"
                          busy={busy}
                          aria-label={`Ask again about: ${line.text}`}
                          onClick={() =>
                            setAside.mutate(
                              { key: line.key, outcome: null },
                              {
                                onSuccess: () =>
                                  done(`To go through again: ${line.text}`, () => {
                                    const lines = block.current?.querySelectorAll<HTMLElement>('[data-line="found"]') ?? []
                                    return [...lines].find((l) => l.dataset.key === line.key) ?? heading.current
                                  }),
                              },
                            )
                          }
                        >
                          Undo
                        </Button>
                      </div>
                    </li>
                  ))}
                </ul>
              </>
            )}
            {problem && (
              <p className={styles.error} role="alert">
                Not saved: {errorText(problem)}
              </p>
            )}
          </>
        )
      )}
      <span className="visually-hidden" role="status">
        {said}
      </span>
    </section>
  )
}

interface AboutProps {
  decisions: readonly Decision[]
  about: number | null
  kind: DecisionKind
  onChange: (about: number | null, kind: DecisionKind) => void
}

/** Which decision a line is about, and what happened to it; a new decision can only be agreed. */
function About({ decisions, about, kind, onChange }: AboutProps) {
  return (
    <>
      <select
        aria-label="About"
        className={controls.select}
        value={about ?? ''}
        onChange={(e) => {
          const next = e.target.value === '' ? null : Number(e.target.value)
          onChange(next, next == null ? 'agreed' : kind === 'agreed' ? 'changed' : kind)
        }}
      >
        <option value="">A new decision</option>
        {decisions.map((d) => (
          <option key={d.id} value={d.id}>
            {decisionName(d)}
          </option>
        ))}
      </select>
      {about != null && (
        <select
          aria-label="What happened to it"
          className={controls.select}
          value={kind}
          onChange={(e) => onChange(about, e.target.value as DecisionKind)}
        >
          <option value="changed">Changed</option>
          <option value="dropped">Dropped</option>
          <option value="agreed">Agreed again</option>
        </select>
      )}
    </>
  )
}

interface FoundProps {
  line: FoundDecision
  /** The meeting's. */
  language: string | null
  decisions: readonly Decision[]
  busy: boolean
  onRecord: (body: RecordDecision) => void
  /** Off while the meeting has no series: there is no log to place the line in yet. */
  withAbout: boolean
  onSetAside: (outcome: 'same' | 'ignored') => void
  onOpenLine: (segmentId: number) => void
}

function FoundLine({ line, language, decisions, busy, onRecord, withAbout, onSetAside, onOpenLine }: FoundProps) {
  const suggested = decisions.find((d) => d.id === line.suggestion?.decision_id)
  const [picked, setChoice] = useState<{ about: number | null; kind: DecisionKind } | null>(null)
  // A pick of a decision that has since left the log falls back to the suggestion.
  const choice = picked && (picked.about == null || decisions.some((d) => d.id === picked.about)) ? picked : null
  const about = choice ? choice.about : (suggested?.id ?? null)
  const kind = choice ? choice.kind : suggested ? (line.suggestion?.kind === 'dropped' ? 'dropped' : 'changed') : 'agreed'

  return (
    <div className={styles.line} role="group" aria-label={line.text} tabIndex={-1} data-line="found" data-key={line.key}>
      <p className={styles.text}>
        <span lang={language ?? undefined}>{line.text}</span>
        <SaidPlaces said={line.said} about={line.text} onOpenLine={onOpenLine} />
      </p>
      <Doubts doubts={doubtsOf('decision', line.said)} />
      {suggested && (
        <p className={styles.muted}>
          Looks {LOOKS[line.suggestion?.kind ?? 'changed']} {decisionName(suggested)}
        </p>
      )}
      {line.unchecked && (
        <p className={styles.muted}>
          The summary engine has not compared this with every earlier decision. Check that it is new before you add it.
        </p>
      )}
      <div className={styles.actions}>
        {withAbout && <About decisions={decisions} about={about} kind={kind} onChange={(a, k) => setChoice({ about: a, kind: k })} />}
        <Button size="sm" variant="primary" busy={busy} onClick={() => onRecord({ kind, text: line.text, decision_id: about })}>
          Add to the log
        </Button>
        {withAbout && (
          <Button size="sm" busy={busy} onClick={() => onSetAside('same')}>
            Same as before
          </Button>
        )}
        <Button size="sm" busy={busy} onClick={() => onSetAside('ignored')}>
          Not a decision
        </Button>
      </div>
    </div>
  )
}

interface RecordedProps {
  version: DecisionVersion
  elsewhere: boolean
  busy: boolean
  onRemove: () => void
  onText: (text: string, saved: () => void) => void
  onOpenLine: (segmentId: number) => void
  done: Done
}

/** One line this meeting put in the log, laid out like a card of the log page. */
function Recorded({ version, elsewhere, busy, onRemove, onText, onOpenLine, done }: RecordedProps) {
  const [editing, setEditing] = useState(false)
  const editButton = useRef<HTMLButtonElement>(null)
  const close = (said: string) => {
    setEditing(false)
    done(said, () => editButton.current)
  }
  return (
    <div className={styles.logged} role="group" aria-label={version.text} tabIndex={-1} data-line="recorded">
      <span className={styles.number}>D-{version.number}</span>
      <div className={styles.cardBody}>
        {editing ? (
          <TextEditor text={version.text} busy={busy} onCancel={() => close('')} onSave={(text) => onText(text, () => close(`Saved: ${text}`))} />
        ) : (
          <p className={styles.cardText}>
            <span lang={version.meeting_language ?? undefined}>{version.text}</span>
            <SaidPlaces said={version.said} about={version.text} onOpenLine={onOpenLine} />
          </p>
        )}
        <Doubts doubts={doubtsOf('decision', version.said)} />
        <div className={styles.cardMeta}>
          <span className={styles.pill} data-kind={version.kind}>
            {KIND_WORDS[version.kind]}
          </span>
          {version.person && <span className={styles.muted}>{version.person}</span>}
          {elsewhere && <span className={styles.muted}>In the log of the series the meeting was in before.</span>}
        </div>
      </div>
      <div className={styles.cardTools}>
        <Button ref={editButton} icon="edit" size="sm" variant="ghost" disabled={editing} busy={busy} aria-label={`Edit: ${version.text}`} onClick={() => setEditing(true)}>
          Edit
        </Button>
        <Button icon="trash" size="sm" variant="ghost" busy={busy} aria-label={`Remove from the log: ${version.text}`} onClick={onRemove}>
          Remove
        </Button>
      </div>
    </div>
  )
}

interface EditorProps {
  text: string
  busy: boolean
  onCancel: () => void
  onSave: (text: string) => void
}

/** The wording of a logged decision, corrected in place. */
export function TextEditor({ text, busy, onCancel, onSave }: EditorProps) {
  const [draft, setDraft] = useState(text)
  const typed = draft.trim()
  const submit = (event: SubmitEvent) => {
    event.preventDefault()
    if (!typed) return
    if (typed === text) onCancel()
    else onSave(typed)
  }
  return (
    <form className={styles.form} aria-label="Edit the decision" onSubmit={submit}>
      <textarea className={controls.textarea} aria-label="Decision" rows={2} maxLength={1000} value={draft} autoFocus onChange={(e) => setDraft(e.target.value)} />
      <div className={styles.actions}>
        <Button size="sm" variant="ghost" className={styles.cancel} onClick={onCancel}>
          Cancel
        </Button>
        <Button size="sm" type="submit" variant="primary" disabled={!typed} busy={busy}>
          Save
        </Button>
      </div>
    </form>
  )
}

interface FormProps {
  decisions: readonly Decision[]
  busy: boolean
  onCancel: () => void
  onRecord: (body: RecordDecision & { decided_on?: string }) => void
  /** For a decision no meeting stands behind: the day it was made, today unless changed. */
  withDay?: boolean
}

export function DecisionForm({ decisions, busy, onCancel, onRecord, withDay }: FormProps) {
  const id = useId()
  const [text, setText] = useState('')
  const [person, setPerson] = useState('')
  const [day, setDay] = useState(() => dayKey(new Date()))
  const [choice, setChoice] = useState<{ about: number | null; kind: DecisionKind }>({ about: null, kind: 'agreed' })
  const submit = (event: SubmitEvent) => {
    event.preventDefault()
    if (!text.trim() || (withDay && !day)) return
    const body = { kind: choice.kind, text: text.trim(), person: person.trim() || null, decision_id: choice.about }
    onRecord(withDay ? { ...body, decided_on: day } : body)
  }
  return (
    <form className={styles.form} aria-label="Add a decision" onSubmit={submit}>
      <label htmlFor={`${id}-text`} className={styles.fieldLabel}>
        What was decided
      </label>
      <textarea id={`${id}-text`} className={controls.textarea} rows={2} maxLength={1000} value={text} autoFocus onChange={(e) => setText(e.target.value)} />
      <label htmlFor={`${id}-person`} className={styles.fieldLabel}>
        Who decided (optional)
      </label>
      <input id={`${id}-person`} className={controls.input} maxLength={100} value={person} onChange={(e) => setPerson(e.target.value)} />
      {withDay && (
        <>
          <label htmlFor={`${id}-day`} className={styles.fieldLabel}>
            Decided on
          </label>
          <input id={`${id}-day`} type="date" className={`${controls.input} ${styles.dayInput}`} value={day} max={dayKey(new Date())} onChange={(e) => setDay(e.target.value)} />
        </>
      )}
      <div className={styles.actions}>
        <About decisions={decisions} about={choice.about} kind={choice.kind} onChange={(about, kind) => setChoice({ about, kind })} />
        <Button size="sm" variant="ghost" className={styles.cancel} onClick={onCancel}>
          Cancel
        </Button>
        <Button size="sm" type="submit" variant="primary" disabled={!text.trim() || (withDay && !day)} busy={busy}>
          Add to the log
        </Button>
      </div>
    </form>
  )
}

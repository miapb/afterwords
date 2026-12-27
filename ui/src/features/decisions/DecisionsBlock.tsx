import { useId, useState, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useDecisionActions, useLogVersionActions, useMeetingDecisions, useSeriesDecisions } from '../../api/queries'
import type { Decision, DecisionKind, DecisionVersion, FoundDecision, Meeting, RecordDecision } from '../../api/types'
import { Button } from '../../components/Button'
import button from '../../components/Button.module.css'
import { Icon } from '../../components/Icon'
import { ErrorState } from '../../components/States'
import { cx } from '../../lib/cx'
import { dayKey } from '../../lib/dates'
import controls from '../../styles/controls.module.css'
import styles from './Decisions.module.css'
import { SERIES_ROW_ID } from './SeriesPicker'

const KIND_WORDS: Record<DecisionKind, string> = { agreed: 'Agreed', changed: 'Changed', dropped: 'Dropped' }
const LOOKS = { same: 'the same as', changed: 'like a change to', dropped: 'like it drops' } as const
const OUTCOME_WORDS = { same: 'Same as before', ignored: 'Not a decision' } as const

const decisionName = (d: Pick<Decision, 'number' | 'title'>) => `D-${String(d.number)} ${d.title}`

/** What the meeting decided, confirmed line by line into the decision log of its series. */
export function DecisionsBlock({ meeting }: { meeting: Meeting }) {
  const view = useMeetingDecisions(meeting.id)
  const log = useSeriesDecisions(meeting.series_id ?? null)
  const { record, setAside, remove } = useDecisionActions(meeting.id)
  const { setText } = useLogVersionActions()
  const [adding, setAdding] = useState(false)
  const headingId = useId()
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
    <section className={styles.section} aria-labelledby={headingId}>
      <div className={styles.blockHead}>
        <h2 id={headingId} className={styles.title}>
          Decisions
        </h2>
        {inSeries && (
          <div className={styles.rowActions}>
            <a className={cx(button.button, button.secondary)} href={`#/decisions/${String(meeting.series_id)}`}>
              Decision log
            </a>
            <Button variant="primary" disabled={adding} onClick={() => setAdding(true)}>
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
                  onCancel={() => setAdding(false)}
                  onRecord={(body) => record.mutate(body, { onSuccess: () => setAdding(false) })}
                />
              </div>
            )}
            {waiting.length > 0 && (
              <>
                <h3 className={styles.subTitle}>Found in the {meeting.recorded ? 'summary' : 'combined summary'}</h3>
                <ul className={styles.cards}>
                  {waiting.map((line) => (
                    <li key={line.key} className={styles.card}>
                      <FoundLine
                        line={line}
                        decisions={decisions}
                        busy={busy}
                        onRecord={inSeries ? (body) => record.mutate({ ...body, candidate_key: line.key }) : chooseSeries}
                        withAbout={inSeries}
                        onSetAside={(outcome) => setAside.mutate({ key: line.key, outcome })}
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
                    {view.data.recorded.map((version) => (
                      <li key={version.id} className={styles.card}>
                        <Recorded
                          version={version}
                          elsewhere={version.series_id !== meeting.series_id}
                          busy={busy}
                          onRemove={() => remove.mutate(version.id)}
                          onText={(text, done) => setText.mutate({ id: version.id, meetingId: meeting.id, text }, { onSuccess: done })}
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
                      <p className={styles.text}>{line.text}</p>
                      <div className={styles.actions}>
                        <span className={styles.pill} data-kind="dropped">
                          {OUTCOME_WORDS[line.outcome]}
                        </span>
                        <Button size="sm" disabled={busy} aria-label={`Ask again about: ${line.text}`} onClick={() => setAside.mutate({ key: line.key, outcome: null })}>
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
  decisions: readonly Decision[]
  busy: boolean
  onRecord: (body: RecordDecision) => void
  /** Off while the meeting has no series: there is no log to place the line in yet. */
  withAbout: boolean
  onSetAside: (outcome: 'same' | 'ignored') => void
}

function FoundLine({ line, decisions, busy, onRecord, withAbout, onSetAside }: FoundProps) {
  const suggested = decisions.find((d) => d.id === line.suggestion?.decision_id)
  const [picked, setChoice] = useState<{ about: number | null; kind: DecisionKind } | null>(null)
  // A pick of a decision that has since left the log falls back to the suggestion.
  const choice = picked && (picked.about == null || decisions.some((d) => d.id === picked.about)) ? picked : null
  const about = choice ? choice.about : (suggested?.id ?? null)
  const kind = choice ? choice.kind : suggested ? (line.suggestion?.kind === 'dropped' ? 'dropped' : 'changed') : 'agreed'

  return (
    <div className={styles.line} role="group" aria-label={line.text}>
      <p className={styles.text}>{line.text}</p>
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
        <Button size="sm" variant="primary" disabled={busy} onClick={() => onRecord({ kind, text: line.text, decision_id: about })}>
          Add to the log
        </Button>
        {withAbout && (
          <Button size="sm" disabled={busy} onClick={() => onSetAside('same')}>
            Same as before
          </Button>
        )}
        <Button size="sm" disabled={busy} onClick={() => onSetAside('ignored')}>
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
  onText: (text: string, done: () => void) => void
}

/** One line this meeting put in the log, laid out like a card of the log page. */
function Recorded({ version, elsewhere, busy, onRemove, onText }: RecordedProps) {
  const [editing, setEditing] = useState(false)
  return (
    <div className={styles.logged}>
      <span className={styles.number}>D-{version.number}</span>
      <div className={styles.cardBody}>
        {editing ? (
          <TextEditor text={version.text} busy={busy} onCancel={() => setEditing(false)} onSave={(text) => onText(text, () => setEditing(false))} />
        ) : (
          <p className={styles.cardText}>{version.text}</p>
        )}
        <div className={styles.cardMeta}>
          <span className={styles.pill} data-kind={version.kind}>
            {KIND_WORDS[version.kind]}
          </span>
          {version.person && <span className={styles.muted}>{version.person}</span>}
          {elsewhere && <span className={styles.muted}>In the log of the series the meeting was in before.</span>}
        </div>
      </div>
      <div className={styles.cardTools}>
        <Button icon="edit" size="sm" variant="ghost" disabled={busy || editing} aria-label={`Edit: ${version.text}`} onClick={() => setEditing(true)}>
          Edit
        </Button>
        <Button icon="trash" size="sm" variant="ghost" disabled={busy} aria-label={`Remove from the log: ${version.text}`} onClick={onRemove}>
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
        <Button size="sm" type="submit" variant="primary" disabled={busy || !typed}>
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
        <Button size="sm" type="submit" variant="primary" disabled={busy || !text.trim() || (withDay && !day)}>
          Add to the log
        </Button>
      </div>
    </form>
  )
}

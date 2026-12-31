import { Fragment, useCallback, useId, useRef, useState, type CSSProperties, type ReactNode, type Ref } from 'react'
import { errorText } from '../../api/errors'
import { useComparisonChoices } from '../../api/queries'
import type { Comparison, Disagreement, Job, MeetingDetail, NoteSource } from '../../api/types'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Icon } from '../../components/Icon'
import { Popover } from '../../components/Popover'
import { ErrorState, Loading } from '../../components/States'
import { choicesLine, choicesSupported } from '../../lib/compare'
import { cx } from '../../lib/cx'
import { formatTimestamp } from '../../lib/format'
import { personColor } from '../../lib/personColor'
import { compareRun } from '../../lib/status'
import controls from '../../styles/controls.module.css'
import { ApplyChoices } from './ApplyChoices'
import { CompareRunStatus } from './CompareControls'
import styles from './ComparisonView.module.css'
import bar from './MeetingTopBar.module.css'
import { OLDER_VERSION_HINT, type ShownComparison } from './useShownComparison'

interface Props {
  detail: MeetingDetail
  liveJob: Job | undefined
  version: ShownComparison
  onOpenLine: (segmentId: number) => void
  headingRef: Ref<HTMLHeadingElement>
}

/** The comparison as its own view: disagreements first, then what only one has, then the rest. */
export function ComparisonView({ detail, liveJob, version, onOpenLine, headingRef }: Props) {
  const { shown, older, olderQuery } = version
  const headingId = useId()
  const focusHeading = useCallback(() => document.getElementById(headingId)?.focus({ preventScroll: true }), [headingId])
  const run = compareRun(detail.meeting, liveJob)
  const working = run.kind === 'queued' || run.kind === 'running'
  return (
    <section className={styles.view} aria-labelledby={headingId}>
      <h2 ref={headingRef} id={headingId} className={styles.heading} tabIndex={-1}>
        Differences
      </h2>
      {older && <p className={styles.muted}>{OLDER_VERSION_HINT}</p>}
      <CompareRunStatus detail={detail} liveJob={liveJob} focusNext={focusHeading} />
      {older && olderQuery.isPending && <Loading label="Loading the version" />}
      {older && olderQuery.isError && <ErrorState error={olderQuery.error} />}
      {shown && (
        <Result
          comparison={shown}
          stale={shown.notes_changed && !working}
          onOpenLine={onOpenLine}
          meetingRecorded={detail.meeting.recorded}
          choosing={older ? null : { detail, liveJob }}
        />
      )}
    </section>
  )
}

type Kind = 'all' | 'disagreements' | 'only' | 'both'

const whose = (source: NoteSource) => (source.mine ? 'You' : source.author)

/** Yours first, then the others in the order the run had them. */
function ordered(sources: readonly NoteSource[]): NoteSource[] {
  return [...sources.filter((s) => s.mine), ...sources.filter((s) => !s.mine)]
}

interface ResultProps {
  comparison: Comparison
  stale: boolean
  onOpenLine: (segmentId: number) => void
  meetingRecorded: boolean
  /** Set for the latest version, whose choices can change; an earlier one shows its own as they were. */
  choosing: { detail: MeetingDetail; liveJob: Job | undefined } | null
}

function Result({ comparison, stale, onOpenLine, meetingRecorded, choosing }: ResultProps) {
  const [kind, setKind] = useState<Kind>('all')
  const [person, setPerson] = useState<string | null>(null)
  const [bothOpen, setBothOpen] = useState(false)
  const sources = ordered(comparison.sources)
  const rank = (source: NoteSource) => {
    const i = sources.findIndex((s) => s.label === source.label)
    return i === -1 ? sources.length : i
  }

  const who = sources.some((s) => s.label === person) ? person : null
  const has = (source: NoteSource) => who == null || source.label === who
  const disagreements = comparison.disagreements.filter((d) => d.claims.some((c) => has(c.source)))
  const onlyInOne = comparison.only_in_one.filter((p) => has(p.source))
  const shared = comparison.shared.filter((p) => p.sources.some(has))
  const counts = { disagreements: disagreements.length, only: onlyInOne.length, both: shared.length }
  // A person can leave the chosen group empty; its chip is then disabled, so everything shows again.
  const showing: Kind = kind !== 'all' && counts[kind] === 0 ? 'all' : kind
  const show = (k: Kind) => showing === 'all' || showing === k

  const bySource = sources
    .map((source) => ({ source, points: onlyInOne.filter((p) => p.source.label === source.label) }))
    .filter((g) => g.points.length > 0)

  return (
    <>
      {(stale || comparison.transcript_used) && (
        <p className={styles.muted}>
          {[
            stale && 'The notes have changed since this comparison was made.',
            comparison.transcript_used && 'The transcript is evidence, not the truth. Check before you send.',
          ]
            .filter(Boolean)
            .join(' ')}
        </p>
      )}
      <div className={styles.filters}>
        <Chips
          label="Show"
          value={showing}
          onChange={(k) => {
            setKind(k)
            if (k === 'both') setBothOpen(true)
          }}
          items={[
            { value: 'all', label: 'All' },
            { value: 'disagreements', label: `Disagreements (${String(counts.disagreements)})`, disabled: counts.disagreements === 0 },
            { value: 'only', label: `Only in one (${String(counts.only)})`, disabled: counts.only === 0 },
            { value: 'both', label: `In both (${String(counts.both)})`, disabled: counts.both === 0 },
          ]}
        />
        {sources.length > 2 && (
          <Chips
            label="Whose notes"
            value={who ?? ''}
            onChange={(label) => setPerson(label || null)}
            items={[{ value: '', label: 'Everyone' }, ...sources.map((s) => ({ value: s.label, label: whose(s) }))]}
          />
        )}
      </div>

      {show('disagreements') && (
        <Group title="Disagreements" count={counts.disagreements} quiet>
          {disagreements.length === 0 ? (
            <p className={styles.muted}>No disagreements found.</p>
          ) : (
            <Disagreements
              comparison={comparison}
              shown={disagreements}
              rank={rank}
              onOpenLine={onOpenLine}
              meetingRecorded={meetingRecorded}
              choosing={choosing}
            />
          )}
        </Group>
      )}

      {show('only') && (
        <Group title="Only in one" count={counts.only} quiet>
          {bySource.length === 0 ? (
            <p className={styles.muted}>Nothing was only in one of the notes.</p>
          ) : (
            <ul className={styles.topics}>
              {bySource.map(({ source, points }) => (
                <li
                  key={source.label}
                  className={styles.item}
                  style={{ '--dot': source.mine ? 'var(--accent)' : personColor(source.author) } as CSSProperties}
                >
                  <div className={styles.head}>
                    <h4 className={styles.topic}>{source.mine ? 'Only in your notes' : `Only in the notes from ${source.author}`}</h4>
                  </div>
                  <ul className={cx(styles.points, styles.dotted)}>
                    {points.map((point, i) => (
                      <li key={i} className={styles.text}>
                        {point.text}
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          )}
        </Group>
      )}

      {show('both') && (
        <InBoth open={bothOpen} onToggle={() => setBothOpen(!bothOpen)} count={counts.both}>
          {shared.length === 0 ? (
            <p className={styles.muted}>Nothing was found in both.</p>
          ) : (
            <ul className={styles.compact}>
              {shared.map((point, i) => (
                <li key={i} className={styles.sharedPoint}>
                  {/* With two notes every point is in both; with more, say which have it. */}
                  {point.sources.length < sources.length && (
                    <span className={styles.tags}>
                      <span className="visually-hidden">In the notes of </span>
                      {[...point.sources].sort((a, b) => rank(a) - rank(b)).map((s) => (
                        <Tag key={s.label} source={s} />
                      ))}
                    </span>
                  )}
                  <span className={styles.text}>{point.text}</span>
                </li>
              ))}
            </ul>
          )}
        </InBoth>
      )}
    </>
  )
}

interface ChipItem<T extends string> {
  value: T
  label: string
  disabled?: boolean
}

/** Single choice, as the filters on the action items page. */
function Chips<T extends string>({ label, items, value, onChange }: { label: string; items: ChipItem<T>[]; value: T; onChange: (value: T) => void }) {
  return (
    <div role="group" aria-label={label} className={styles.chips}>
      {items.map((item) => {
        const on = item.value === value
        return (
          <button
            key={item.value}
            type="button"
            className={cx(styles.chip, on && styles.chipOn, 'press')}
            aria-pressed={on}
            disabled={item.disabled}
            onClick={() => onChange(item.value)}
          >
            {item.label}
          </button>
        )
      })}
    </div>
  )
}

interface GroupProps {
  title: string
  count: number
  /** The title is only read out: the filter above already says what the group is. */
  quiet?: boolean
  children: ReactNode
}

function Group({ title, count, quiet, children }: GroupProps) {
  const id = useId()
  return (
    <section className={styles.group} aria-labelledby={id}>
      <h3 id={id} className={cx(styles.groupTitle, quiet && 'visually-hidden')}>
        {title} <span className={cx(styles.count, 'num')}>{count}</span>
      </h3>
      {children}
    </section>
  )
}

function InBoth({ open, onToggle, count, children }: { open: boolean; onToggle: () => void; count: number; children: ReactNode }) {
  const id = useId()
  return (
    <section className={styles.group} aria-labelledby={`${id}-title`}>
      <h3 className={styles.groupTitle}>
        <button
          id={`${id}-title`}
          type="button"
          className={cx(styles.disclosure, open && styles.disclosureOpen, 'press')}
          aria-expanded={open}
          aria-controls={`${id}-body`}
          onClick={onToggle}
        >
          <Icon name="chevron" size={14} />
          In both ({count})
        </button>
      </h3>
      <div id={`${id}-body`} hidden={!open}>
        {children}
      </div>
    </section>
  )
}

function Tag({ source }: { source: NoteSource }) {
  return <span className={cx(styles.tag, source.mine && styles.tagMine)}>{whose(source)}</span>
}

interface DisagreementsProps {
  comparison: Comparison
  /** The ones the person filter leaves. */
  shown: Disagreement[]
  rank: (source: NoteSource) => number
  onOpenLine: (segmentId: number) => void
  meetingRecorded: boolean
  choosing: ResultProps['choosing']
}

/** One section per topic: what the recording says, then the claims to choose from. */
function Disagreements({ comparison, shown, rank, onOpenLine, meetingRecorded, choosing }: DisagreementsProps) {
  const [problem, setProblem] = useState<{ index: number | null; text: string } | null>(null)
  const choices = useComparisonChoices(comparison.meeting_id, comparison.id, (change, e) =>
    setProblem({
      index: change.action === 'set' ? change.index : null,
      text: `${change.action === 'set' ? 'Your choice was' : 'The choices were'} not saved, so they are back as they were: ${errorText(e)}`,
    }),
  )
  // An older service sends no positions or choices: the disagreements are shown without radios.
  const supported = choicesSupported(comparison)
  const editable = choosing != null && supported
  const choose = (change: Parameters<typeof choices.mutate>[0]) => {
    setProblem(null)
    choices.mutate(change)
  }
  return (
    <>
      {editable && (
        <ChoicesBar comparison={comparison} onAccept={() => choose({ action: 'accept' })} onClear={() => choose({ action: 'clear' })} />
      )}
      {problem?.index == null && problem && (
        <p className={styles.error} role="alert">
          {problem.text}
        </p>
      )}
      <ol className={styles.topics}>
        {shown.map((item) => {
          const index = supported ? item.index : comparison.disagreements.indexOf(item)
          return (
            <li key={index} className={styles.item}>
              <DisagreementBlock
                item={item}
                index={index}
                rank={rank}
                recorded={comparison.transcript_used}
                noRecording={!meetingRecorded}
                name={`choice-${String(comparison.id)}-${String(index)}`}
                choices={supported ? (editable ? 'editable' : 'shown') : 'none'}
                onChoose={(choice) => choose({ action: 'set', index, choice })}
                onOpenLine={onOpenLine}
              />
              {problem?.index === index && (
                <p className={cx(styles.error, styles.itemError)} role="alert">
                  {problem.text}
                </p>
              )}
            </li>
          )
        })}
      </ol>
      {editable && (
        <div className={styles.update}>
          <ApplyChoices detail={choosing.detail} comparison={comparison} liveJob={choosing.liveJob} above />
        </div>
      )}
    </>
  )
}

/** How many are left, with the two actions on all of them. */
function ChoicesBar({ comparison, onAccept, onClear }: { comparison: Comparison; onAccept: () => void; onClear: () => void }) {
  const [confirming, setConfirming] = useState(false)
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const suggested = comparison.disagreements.filter((d) => d.choice == null && d.suggested != null).length
  const anySuggested = comparison.disagreements.some((d) => d.suggested != null)
  const chosen = comparison.disagreements.some((d) => d.choice != null)
  const close = () => {
    setConfirming(false)
    trigger.current?.focus()
  }
  return (
    <div className={styles.bar}>
      {/* Only the count changes as choices are made, so this says little. */}
      <p className="visually-hidden" aria-live="polite">
        {choicesLine(comparison.disagreements)}
      </p>
      <div className={styles.barActions}>
        {/* aria-disabled, not disabled, so focus stays on the button that just did its work. */}
        {anySuggested && (
          <Button
            size="sm"
            aria-disabled={suggested === 0 ? true : undefined}
            onClick={() => {
              if (suggested > 0) onAccept()
            }}
          >
            Accept suggestions
          </Button>
        )}
        <div className={floating.anchor} ref={anchor}>
          <Button
            ref={trigger}
            size="sm"
            aria-disabled={chosen ? undefined : true}
            onClick={() => {
              if (chosen) setConfirming(true)
            }}
          >
            Clear choices
          </Button>
          {confirming && (
            <Popover label="Clear every choice?" anchor={anchor} trigger={trigger} onClose={() => setConfirming(false)}>
              <div className={bar.confirm}>
                <p className={bar.confirmTitle}>Clear every choice?</p>
                <p className={bar.confirmText}>The combined summary stays as it is.</p>
                <div className={bar.confirmActions}>
                  <Button size="sm" variant="ghost" data-autofocus onClick={close}>
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    onClick={() => {
                      close()
                      onClear()
                    }}
                  >
                    Clear choices
                  </Button>
                </div>
              </div>
            </Popover>
          )}
        </div>
      </div>
    </div>
  )
}

type Choice = NonNullable<Disagreement['choice']>

interface BlockProps {
  item: Disagreement
  index: number
  rank: (source: NoteSource) => number
  /** The run had the transcript. */
  recorded: boolean
  /** The meeting has no recording at all. */
  noRecording: boolean
  name: string
  /** shown: an earlier version's choices, fixed; none: a service without choices, so no radios. */
  choices: 'editable' | 'shown' | 'none'
  onChoose: (choice: Choice) => void
  onOpenLine: (segmentId: number) => void
}

/** Whose it is, then what they wrote. */
function ClaimText({ claim, supported }: { claim: Disagreement['claims'][number]; supported: boolean }) {
  return (
    <span className={styles.claimBody}>
      <span className={styles.who}>{whose(claim.source)}</span>
      <span>
        <span className={styles.text}>{claim.text}</span>
        {supported && (
          <span className={styles.supported}>
            <Icon name="check" size={14} />
            Supported by the recording
          </span>
        )}
      </span>
    </span>
  )
}

function DisagreementBlock({ item, index, rank, recorded, noRecording, name, choices, onChoose, onOpenLine }: BlockProps) {
  const topicId = useId()
  const { transcript, choice } = item
  const supported = transcript.status === 'supports' ? transcript.supports : null
  // Yours first; each keeps its position in the comparison, which is what a choice names.
  const claims = item.claims.map((claim, position) => ({ claim, position })).sort((a, b) => rank(a.claim.source) - rank(b.claim.source))
  // With three or more claims, some can be kept open while the rest are left out.
  const several = item.claims.length > 2
  const kept =
    choice == null
      ? []
      : choice.kind === 'both'
        ? item.claims.map((_, position) => position)
        : choice.kind === 'several'
          ? (choice.claims ?? [])
          : choice.claim == null
            ? []
            : [choice.claim]
  // The last tick stays: only Clear choices takes a choice away.
  const keep = (positions: number[]) => {
    const [only] = positions
    if (only == null) return
    if (positions.length === 1) onChoose({ kind: 'claim', claim: only })
    else if (positions.length === item.claims.length) onChoose({ kind: 'both', claim: null })
    else onChoose({ kind: 'several', claim: null, claims: [...positions].sort((a, b) => a - b) })
  }
  const lines = transcript.status === 'supports' || transcript.status === 'not_settled' ? transcript.lines : []
  const quiet = noRecording
    ? 'This meeting has no recording.'
    : !recorded
      ? 'The transcript was not part of this comparison.'
      : supported == null
        ? 'Nothing in the recording settles this one.'
        : null
  return (
    <>
      <div className={styles.head}>
        <span className={cx(styles.number, 'num')} aria-hidden="true">
          {index + 1}
        </span>
        <h4 id={topicId} className={styles.topic}>
          {item.topic || 'Untitled'}
        </h4>
      </div>
      <p className={cx(styles.recording, noRecording && 'visually-hidden')}>
        <span className={styles.recordingLabel}>In the recording:</span> {[transcript.comment, quiet].filter(Boolean).join(' ')}
        {lines.map((line) => (
          <Fragment key={line.segment_id}>
            {' '}
            <button
              type="button"
              className={cx(styles.time, 'num')}
              aria-label={`Open the transcript at ${formatTimestamp(line.start_ms)}`}
              title={line.speaker ? `${line.speaker}: ${line.text}` : line.text}
              onClick={() => onOpenLine(line.segment_id)}
            >
              {formatTimestamp(line.start_ms)}
            </button>
          </Fragment>
        ))}
      </p>
      {choices === 'none' ? (
        <ul className={styles.claims}>
          {claims.map(({ claim, position }) => (
            <li key={position} className={cx(styles.claim, styles.claimFixed)}>
              <ClaimText claim={claim} supported={supported?.label === claim.source.label} />
            </li>
          ))}
        </ul>
      ) : (
        <div role={several ? 'group' : 'radiogroup'} aria-labelledby={topicId} className={styles.claims}>
          {claims.map(({ claim, position }) => {
            return (
              <label key={position} className={styles.claim}>
                {several ? (
                  <input
                    type="checkbox"
                    className={controls.check}
                    checked={kept.includes(position)}
                    disabled={choices !== 'editable'}
                    onChange={() => keep(kept.includes(position) ? kept.filter((p) => p !== position) : [...kept, position])}
                  />
                ) : (
                  <input
                    type="radio"
                    className={controls.radio}
                    name={name}
                    checked={choice?.kind === 'claim' && choice.claim === position}
                    disabled={choices !== 'editable'}
                    onChange={() => onChoose({ kind: 'claim', claim: position })}
                  />
                )}
                <ClaimText claim={claim} supported={supported?.label === claim.source.label} />
              </label>
            )
          })}
          <label className={styles.claim}>
            <input
              type={several ? 'checkbox' : 'radio'}
              className={several ? controls.check : controls.radio}
              name={several ? undefined : name}
              checked={choice?.kind === 'both'}
              disabled={choices !== 'editable'}
              onChange={() => {
                if (choice?.kind !== 'both') onChoose({ kind: 'both', claim: null })
              }}
            />
            <span className={styles.who}>{several ? 'Keep all' : 'Keep both'}</span>
          </label>
        </div>
      )}
    </>
  )
}

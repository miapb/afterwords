import { useRef, useState, type ReactNode } from 'react'
import { errorText } from '../../api/errors'
import { useCompareInfo, useCompareNotes, useEngines, useRetryMeeting } from '../../api/queries'
import type { Job, MeetingDetail } from '../../api/types'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Icon } from '../../components/Icon'
import { Popover } from '../../components/Popover'
import { ProgressBar } from '../../components/ProgressBar'
import { acceptHost, hostKey, KEPT_UNTIL_NOW, mustAsk, storedHosts } from '../../lib/cloudHosts'
import { CHANGED_TOO_MUCH, changedTooMuch, choicesCloudText, cloudText, editedSinceStarted, reasonText } from '../../lib/compare'
import { cx } from '../../lib/cx'
import { engineName, findEngine, movedDestination, retryLabel, WHERE_UNCHECKED, whereUnchecked } from '../../lib/engines'
import { compareRun, workingText } from '../../lib/status'
import { combinedKey, saveTypedText, useCombinedDraft, useCombinedDrafts } from './combinedDraftsContext'
import styles from './Compare.module.css'
import bar from './MeetingTopBar.module.css'
import { useNoteDrafts } from './noteDraftsContext'

interface Props {
  detail: MeetingDetail
  liveJob: Job | undefined
  /** The "Add notes" button, which sits in the same row. */
  addButton: ReactNode
}

/** "Compare and combine": asks first where needed, then shows the job's progress or failure. */
export function CompareControls({ detail, liveJob, addButton }: Props) {
  const { meeting, comparison } = detail
  const hasOthers = (detail.other_notes ?? []).length > 0
  const info = useCompareInfo(meeting.id, true)
  const run = compareRun(meeting, liveJob)
  const compare = useCompareNotes(meeting.id)
  const notes = useNoteDrafts()
  const combined = useCombinedDrafts()
  const combinedDraft = useCombinedDraft(combinedKey(meeting.id, comparison?.id ?? -1))
  const [askedHosts, setAskedHosts] = useState(storedHosts)
  const [ask, setAsk] = useState<'cloud' | 'edited' | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)

  const engine = findEngine(useEngines().data, info.data?.engine ?? meeting.engine)
  // Until the service has said, a run is taken to leave this PC, so it asks first.
  const cloud = info.data ? !info.data.is_local : !(engine?.is_local ?? false)
  const askTitle = `Compare with ${engineName(info.data?.engine ?? meeting.engine, engine)}?`
  const host = info.data ? hostKey(info.data) : null
  const runs = info.data?.engine ?? meeting.engine
  const acknowledged = !mustAsk(host, runs, askedHosts, detail.kept_engines)
  const working = run.kind === 'queued' || run.kind === 'running'
  // An edit still being typed counts too: it is saved before the run.
  const edited =
    (info.data?.latest_edited ?? false) ||
    (comparison?.edited ?? false) ||
    (comparison != null && combinedDraft != null && combinedDraft.text !== comparison.generated_markdown)
  const unavailable = info.data && !info.data.can_compare && !working ? reasonText(info.data.reason ?? 'Not possible now.') : null

  const start = async (afterEdit: boolean) => {
    setAsk(null)
    trigger.current?.focus()
    const unsaved = await saveTypedText(notes, combined, meeting.id, comparison?.id ?? null)
    if (unsaved) {
      setProblem(`${unsaved.what} not saved, so the comparison did not start: ${errorText(unsaved.error)}`)
      return
    }
    compare.mutate(afterEdit, { onError: (e) => setProblem(`The comparison did not start: ${errorText(e)}`) })
  }
  const next = (step: 'cloud' | 'edited') => {
    if (step === 'cloud' && cloud && !acknowledged) setAsk('cloud')
    else if (edited) setAsk('edited')
    else void start(false)
  }

  // aria-disabled, not disabled: the button keeps focus once the run it started is under way.
  const blocked = !info.data?.can_compare || working || compare.isPending

  // One tree either way, so "Add notes" keeps its place, and focus, when the first note arrives.
  const offered = hasOthers || comparison != null

  // Sits just above the button row, so "Compare again" is the action next to it.
  const stale = comparison?.notes_changed && !working

  return (
    <>
      {stale && <p className={styles.stale}>The notes have changed since this comparison was made.</p>}
      <div className={styles.actions}>
        {offered && (
          <div className={floating.anchor} ref={anchor}>
            <Button
              ref={trigger}
              variant="primary"
              aria-disabled={blocked ? true : undefined}
              aria-describedby={unavailable ? `compare-reason-${meeting.id}` : undefined}
              onClick={() => {
                if (blocked) return
                setProblem(null)
                next('cloud')
              }}
            >
              {comparison ? 'Compare again' : 'Compare and combine'}
            </Button>
            {ask === 'cloud' && info.data && (
              <Popover label={askTitle} anchor={anchor} trigger={trigger} className={styles.above} onClose={() => setAsk(null)}>
                <div className={bar.confirm}>
                  <p className={bar.confirmTitle}>{askTitle}</p>
                  <p className={styles.cloudNotice}>
                    <Icon name="cloud" size={15} />
                    <span>
                      {detail.kept_engines?.includes(runs) && `${KEPT_UNTIL_NOW} `}
                      {cloudText(info.data)}
                    </span>
                  </p>
                  <div className={bar.confirmActions}>
                    <Button size="sm" variant="ghost" data-autofocus onClick={() => {
                      setAsk(null)
                      trigger.current?.focus()
                    }}>
                      Cancel
                    </Button>
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={() => {
                        if (host) setAskedHosts(acceptHost(host))
                        next('edited')
                      }}
                    >
                      Continue
                    </Button>
                  </div>
                </div>
              </Popover>
            )}
            {ask === 'edited' && (
              <Popover label="Compare again?" anchor={anchor} trigger={trigger} className={styles.above} onClose={() => setAsk(null)}>
                <div className={bar.confirm}>
                  <p className={bar.confirmTitle}>Compare again?</p>
                  <p className={bar.confirmText}>Your edited combined summary is kept as an earlier version.</p>
                  <div className={bar.confirmActions}>
                    <Button size="sm" variant="ghost" data-autofocus onClick={() => {
                      setAsk(null)
                      trigger.current?.focus()
                    }}>
                      Cancel
                    </Button>
                    <Button size="sm" variant="primary" onClick={() => void start(true)}>
                      Compare again
                    </Button>
                  </div>
                </div>
              </Popover>
            )}
          </div>
        )}
        {addButton}
      </div>
      {offered && (
        <>
          {unavailable && (
            <p id={`compare-reason-${meeting.id}`} className={styles.muted}>
              {unavailable}
            </p>
          )}
          <CompareRunStatus detail={detail} liveJob={liveJob} starting={compare.isPending} />
          {problem && (
            <p className={styles.error} role="alert">
              {problem}
            </p>
          )}
        </>
      )}
    </>
  )
}

interface RunProps {
  detail: MeetingDetail
  liveJob: Job | undefined
  /** A new run is being started, so the last failure is no longer the news. */
  starting?: boolean
}

/** Queued, running with its progress, or failed with Retry; nothing when no run is under way. */
export function CompareRunStatus({ detail, liveJob, starting = false }: RunProps) {
  const { meeting, comparison } = detail
  const run = compareRun(meeting, liveJob)
  const retry = useRetryMeeting(meeting.id)
  const notes = useNoteDrafts()
  const combined = useCombinedDrafts()
  const [problem, setProblem] = useState<string | null>(null)
  const failedJob = meeting.job?.kind === 'compare' ? meeting.job : null
  const engines = useEngines()
  const retried = failedJob?.engine ?? meeting.engine
  const status = findEngine(engines.data, retried)
  const moved = movedDestination(failedJob?.destination, status)
  // Until the engines have loaded, where it goes is unknown, so it counts as leaving this PC.
  const local = status?.is_local ?? retried === 'ollama'
  const retryHost = status ? hostKey({ host: status.host, engine: retried }) : null
  const info = useCompareInfo(meeting.id, failedJob != null)
  const [asking, setAsking] = useState(false)
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const unchecked = whereUnchecked(engines)

  const retryRun = async (agreed = false) => {
    setProblem(null)
    if (!agreed && !local && mustAsk(retryHost, retried, storedHosts(), detail.kept_engines)) {
      setAsking(true)
      return
    }
    const unsaved = await saveTypedText(notes, combined, meeting.id, comparison?.id ?? null)
    if (unsaved) {
      setProblem(`${unsaved.what} not saved, so it was not retried: ${errorText(unsaved.error)}`)
      return
    }
    retry.mutate()
  }

  const failed = run.kind === 'failed' && !starting ? run.error : null
  const choices = run.kind !== 'idle' && run.choices
  const retryTitle = choices ? 'Update the combined summary?' : `Compare with ${engineName(retried, status)}?`
  const statusText =
    run.kind === 'queued'
      ? choices
        ? 'Update of the combined summary queued, starts after the current job.'
        : 'Comparison queued, starts after the current job.'
      : run.kind === 'running'
        ? workingText(choices ? 'Updating the combined summary with your choices' : 'Comparing the notes', '', run.measured)
        : failed != null
          ? changedTooMuch(failed)
            ? CHANGED_TOO_MUCH
            : `${choices ? 'The combined summary could not be updated' : 'The comparison could not be written'}: ${failed.replace(/\.$/, '')}.`
          : null

  return (
    <>
      {/* Only the status words are live; the bar carries the percent. */}
      <div className={cx(styles.run, statusText != null && styles.runShown, failed != null && styles.runFailed)}>
        <div aria-live="polite">{statusText && <p>{statusText}</p>}</div>
        {run.kind === 'running' && run.percent && <span className="num">{run.percent}</span>}
        {failed != null && !editedSinceStarted(failed) && (
          <div className={floating.anchor} ref={anchor}>
            <Button ref={trigger} size="sm" variant="accent" disabled={retry.isPending} onClick={() => void retryRun()}>
              {retry.isPending ? 'Retrying…' : moved ? retryLabel(moved) : 'Retry'}
            </Button>
            {asking && (
              <Popover label={retryTitle} anchor={anchor} trigger={trigger} className={styles.above} onClose={() => setAsking(false)}>
                <div className={bar.confirm}>
                  <p className={bar.confirmTitle}>{retryTitle}</p>
                  <p className={styles.cloudNotice}>
                    <Icon name="cloud" size={15} />
                    <span>
                      {detail.kept_engines?.includes(retried) && `${KEPT_UNTIL_NOW} `}
                      {choices
                        ? choicesCloudText({ destination: status?.destination ?? null })
                        : cloudText({ own_note: true, other_notes: 1, has_transcript: true, ...info.data, destination: status?.destination ?? null })}
                    </span>
                  </p>
                  <div className={bar.confirmActions}>
                    <Button
                      size="sm"
                      variant="ghost"
                      data-autofocus
                      onClick={() => {
                        setAsking(false)
                        trigger.current?.focus()
                      }}
                    >
                      Cancel
                    </Button>
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={() => {
                        if (retryHost) acceptHost(retryHost)
                        setAsking(false)
                        void retryRun(true)
                      }}
                    >
                      Continue
                    </Button>
                  </div>
                </div>
              </Popover>
            )}
          </div>
        )}
      </div>
      {failed != null && !editedSinceStarted(failed) && unchecked && <p className={styles.muted}>{WHERE_UNCHECKED}</p>}
      {run.kind === 'running' && (
        <div className={styles.progress}>
          <ProgressBar value={run.progress} label={run.choices ? 'Update progress' : 'Comparison progress'} working={!run.measured} />
        </div>
      )}
      {(problem ?? retry.error) && (
        <p className={styles.error} role="alert">
          {problem ?? `Not retried: ${errorText(retry.error)}`}
        </p>
      )}
    </>
  )
}

import { useId, useRef, useState } from 'react'
import { errorText } from '../../api/errors'
import { useCodeInsightActions, useCodeInsights, useEngines } from '../../api/queries'
import type { CodeInsight, CodeInsights as Data, EngineStatus, SentFile } from '../../api/types'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Icon } from '../../components/Icon'
import { MarkdownView } from '../../components/Markdown'
import { Popover } from '../../components/Popover'
import { acceptHost, CODE_CLOUD_HOSTS_KEY, hostKey, storedHosts } from '../../lib/cloudHosts'
import { codeSentText, fileCount, referencedFile, sentLocation } from '../../lib/codeInsights'
import { reasonText } from '../../lib/compare'
import { cx } from '../../lib/cx'
import { engineName, findEngine } from '../../lib/engines'
import styles from './CodeSection.module.css'
import bar from './MeetingTopBar.module.css'
import type { Flash } from './MeetingTopBar'

interface Props {
  meetingId: number
  /** Some job is running now, so a queued run waits for it. */
  queueBusy: boolean
  onFlash: (flash: Flash) => void
  onError: (message: string) => void
}

/**
 * The button that sends the strongest matches to the engine, and what it wrote. Nothing at all from a
 * service without code insights.
 */
export function CodeInsights({ meetingId, queueBusy, onFlash, onError }: Props) {
  const query = useCodeInsights(meetingId)
  const { write, retry, remove } = useCodeInsightActions(meetingId)
  const engines = useEngines().data
  // 'write' for a new run, or the id of a failed version to write again.
  const [confirming, setConfirming] = useState<'write' | number | null>(null)
  const [acceptedHosts, setAcceptedHosts] = useState(() => storedHosts(CODE_CLOUD_HOSTS_KEY))
  const [problem, setProblem] = useState<string | null>(null)
  const [showEarlier, setShowEarlier] = useState(false)
  const anchor = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  const headingId = useId()
  const reasonId = useId()

  const data = query.data
  if (!data) return null
  const versions = data.versions
  const pending = versions.some((v) => v.state === 'pending') || write.isPending || retry.isPending
  const reason = !data.can_write && !pending && data.reason ? reasonText(data.reason) : null
  const target = ownTarget(data, engines)

  const start = (acknowledged = false) => {
    if (!data.can_write || pending) return
    if (!acknowledged && needsConsent(target, acceptedHosts)) {
      setConfirming('write')
      return
    }
    setProblem(null)
    write.mutate(data.engine, { onError: (e) => setProblem(`Not started: ${errorText(e)}`) })
  }

  const writeAgain = (v: CodeInsight, acknowledged = false) => {
    if (!acknowledged && needsConsent(retryTarget(v, data, engines), acceptedHosts)) {
      setConfirming(v.id)
      return
    }
    setProblem(null)
    retry.mutate(v.id, { onError: (e) => setProblem(`Not retried: ${errorText(e)}`) })
  }

  const accept = (host: string) => {
    setAcceptedHosts(acceptHost(host, CODE_CLOUD_HOSTS_KEY))
    setConfirming(null)
  }

  const copy = (file: SentFile) => {
    navigator.clipboard.writeText(sentLocation(file)).then(
      () => onFlash({ text: 'Path copied' }),
      () => onError('Not copied: the clipboard could not be written.'),
    )
  }

  const retryConsent = (v: CodeInsight): Consent => {
    const shown = retryTarget(v, data, engines)
    return {
      name: shown.name,
      notice: codeSentText(shown.destination),
      onContinue: () => {
        accept(shown.host)
        writeAgain(v, true)
      },
    }
  }

  const [newest, ...earlier] = versions
  const shown = showEarlier ? versions : newest ? [newest] : []

  return (
    <div className={styles.insights}>
      {data.has_strong_matches ? (
        <div className={styles.write}>
          <div className={cx(floating.anchor, styles.writeButton)} ref={anchor}>
            <Button
              ref={button}
              size="sm"
              variant="accent"
              aria-disabled={!data.can_write || pending ? true : undefined}
              aria-describedby={reason ? reasonId : undefined}
              onClick={() => start()}
            >
              Write code insights
            </Button>
            {confirming === 'write' && (
              <Popover
                label={`Ask ${target.name}?`}
                anchor={anchor}
                trigger={button}
                align="start"
                onClose={() => setConfirming(null)}
              >
                <CloudConsent
                  name={target.name}
                  notice={codeSentText(target.destination)}
                  onCancel={() => {
                    setConfirming(null)
                    button.current?.focus()
                  }}
                  onContinue={() => {
                    accept(target.host)
                    start(true)
                  }}
                />
              </Popover>
            )}
          </div>
          {reason && (
            <p id={reasonId} className={styles.muted}>
              {reason}
            </p>
          )}
        </div>
      ) : (
        <p className={styles.muted}>No match is strong enough to write code insights from.</p>
      )}
      {problem && (
        <p className={styles.error} role="alert">
          {problem}
        </p>
      )}

      {shown.length > 0 && (
        <section aria-labelledby={headingId}>
          <h3 id={headingId} className={styles.insightsHeading}>
            Code insights
          </h3>
          {shown.map((v) => (
            <Version
              key={v.id}
              insight={v}
              retrying={retry.isPending && retry.variables === v.id}
              queueBusy={queueBusy}
              consent={confirming === v.id ? retryConsent(v) : null}
              onCancelRetry={() => setConfirming(null)}
              onRetry={() => writeAgain(v)}
              onDelete={() => remove.mutate(v.id, { onError: (e) => setProblem(`Not deleted: ${errorText(e)}`) })}
              onCopy={copy}
            />
          ))}
          {earlier.length > 0 && (
            <Button size="sm" variant="ghost" className={styles.earlier} onClick={() => setShowEarlier((s) => !s)}>
              {showEarlier ? 'Hide earlier versions' : `Show earlier versions (${earlier.length})`}
            </Button>
          )}
        </section>
      )}
    </div>
  )
}

interface VersionProps {
  insight: CodeInsight
  retrying: boolean
  queueBusy: boolean
  /** The cloud consent for writing again, shown over Retry. */
  consent: Consent | null
  onCancelRetry: () => void
  onRetry: () => void
  onDelete: () => void
  onCopy: (file: SentFile) => void
}

function Version({ insight: v, retrying, queueBusy, consent, onCancelRetry, onRetry, onDelete, onCopy }: VersionProps) {
  const retryAnchor = useRef<HTMLDivElement>(null)
  const retryButton = useRef<HTMLButtonElement>(null)
  const closeConsent = () => {
    onCancelRetry()
    retryButton.current?.focus()
  }

  if (v.state === 'pending') {
    const waiting = !retrying && v.job_state === 'queued' && queueBusy
    return (
      <p className={styles.muted} role="status">
        {waiting ? 'Waiting for other work to finish…' : 'Writing code insights…'}
      </p>
    )
  }
  if (v.state === 'failed') {
    return (
      <div className={styles.failed}>
        <p>{v.error ?? 'The code insights could not be written.'}</p>
        <div className={styles.actions}>
          <div className={floating.anchor} ref={retryAnchor}>
            <Button
              ref={retryButton}
              size="sm"
              variant="accent"
              aria-disabled={retrying ? true : undefined}
              onClick={() => !retrying && onRetry()}
            >
              {retrying ? 'Retrying…' : 'Retry'}
            </Button>
            {consent && (
              <Popover label={`Ask ${consent.name}?`} anchor={retryAnchor} trigger={retryButton} align="start" onClose={onCancelRetry}>
                <CloudConsent {...consent} onCancel={closeConsent} />
              </Popover>
            )}
          </div>
          <Button icon="trash" size="sm" variant="ghost" onClick={onDelete} aria-label="Delete these code insights">
            Delete
          </Button>
        </div>
      </div>
    )
  }

  const inlineCode = (code: string) => {
    const file = referencedFile(code, v)
    if (!file) return null
    const location = sentLocation(file)
    return (
      <button type="button" className={styles.fileLink} title={`Copy path ${location}`} aria-label={`Copy path ${location}`} onClick={() => onCopy(file)}>
        <code>{code}</code>
      </button>
    )
  }

  return (
    <div className={styles.version}>
      {v.nothing_found ? (
        <p className={styles.muted}>Nothing in the matched code was worth noting.</p>
      ) : (
        <MarkdownView text={v.body_markdown ?? ''} inlineCode={inlineCode} />
      )}
      {v.note && <p className={styles.muted}>{v.note}</p>}
      <div className={styles.byline}>
        <span>
          {`Written from ${fileCount(v.files.length)}`}
          {v.partial ? ', some left out to fit the engine' : ''}
          {v.summary_changed ? '. The summary has changed since.' : ''}
        </span>
        <Button size="sm" variant="ghost" onClick={onDelete} aria-label="Delete these code insights">
          Delete
        </Button>
      </div>
    </div>
  )
}

interface Consent {
  name: string
  notice: string
  onContinue: () => void
}

/** Asks once per host before code leaves the PC; meeting text agreed to before does not count. */
function CloudConsent({ name, notice, onCancel, onContinue }: Consent & { onCancel: () => void }) {
  return (
    <div className={bar.confirm}>
      <p className={bar.confirmTitle}>Ask {name}?</p>
      <p className={styles.cloudNotice}>
        <Icon name="cloud" size={15} />
        <span>{notice}</span>
      </p>
      <div className={bar.confirmActions}>
        <Button size="sm" variant="ghost" data-autofocus onClick={onCancel}>
          Cancel
        </Button>
        <Button size="sm" variant="primary" onClick={onContinue}>
          Continue
        </Button>
      </div>
    </div>
  )
}

interface Target {
  isLocal: boolean
  host: string
  name: string
  destination: string | null
}

function ownTarget(data: Data, engines: readonly EngineStatus[] | undefined): Target {
  return { isLocal: data.is_local, host: hostKey(data), name: engineName(data.engine, findEngine(engines, data.engine)), destination: data.destination }
}

/** A retry asks the engine of the failed try again, which can differ from the meeting's engine now. */
function retryTarget(v: CodeInsight, data: Data, engines: readonly EngineStatus[] | undefined): Target {
  const engine = v.asked_engine
  if (engine == null || engine === data.engine) return ownTarget(data, engines)
  const status = findEngine(engines, engine)
  // Until the engines have loaded, where it goes is unknown, so it counts as the cloud.
  return {
    isLocal: status?.is_local ?? false,
    host: hostKey({ host: status?.host, engine }),
    name: engineName(engine, status),
    destination: status?.destination ?? null,
  }
}

const needsConsent = (target: Target, accepted: readonly string[]) => !target.isLocal && !accepted.includes(target.host)

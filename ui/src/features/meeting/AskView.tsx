import { useEffect, useId, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { errorText } from '../../api/errors'
import { useEngines, useMeeting, useQuestionActions, useQuestions } from '../../api/queries'
import type { EngineName, EngineStatus, Question, QuestionThread } from '../../api/types'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Icon } from '../../components/Icon'
import { MarkdownView } from '../../components/Markdown'
import { Popover } from '../../components/Popover'
import { ErrorState, Loading } from '../../components/States'
import { acceptHost, hostKey, KEPT_UNTIL_NOW, mustAsk, storedHosts } from '../../lib/cloudHosts'
import { reasonText } from '../../lib/compare'
import { cx } from '../../lib/cx'
import { engineName, findEngine } from '../../lib/engines'
import { formatTimestamp } from '../../lib/format'
import { FLASH_MS } from '../../lib/useSavedFlash'
import { unsentQuestions } from './unsentQuestions'
import styles from './AskView.module.css'
import bar from './MeetingTopBar.module.css'
import drawer from './TranscriptDrawer.module.css'
import { ASK_TOGGLE_ID, TRANSCRIPT_TOGGLE_ID } from './transcriptToggle'

export const ASK_FIELD_ID = 'ask-field'
const MAX_QUESTION_CHARS = 2000

const EXAMPLES = ['What was decided?', 'What are the action items, and who owns them?', 'Which questions were left open?']

interface Props {
  meetingId: number
  /** Some job is running now, so a queued question waits for it. */
  queueBusy: boolean
  /** Lies over the page (narrow window) instead of beside it. */
  overlay: boolean
  /** Closed, and on its way out: seen, but no longer there to use. */
  leaving: boolean
  onClose: () => void
  onOpenLine: (segmentId: number) => void
}

/**
 * Questions about this one meeting, answered from its own material, as a chat beside the page: newest
 * at the bottom, the field under it. It has the transcript's place while it is open.
 */
export function AskPanel({ meetingId, queueBusy, overlay, leaving, onClose, onOpenLine }: Props) {
  const thread = useQuestions(meetingId, true)
  const { ask, retry, remove } = useQuestionActions(meetingId)
  const engines = useEngines().data
  const kept = useMeeting(meetingId).data?.kept_engines ?? []
  const [text, setTyped] = useState(() => unsentQuestions.get(meetingId) ?? '')
  const setText = (next: string | ((now: string) => string)) =>
    setTyped((now) => {
      const value = typeof next === 'function' ? next(now) : next
      if (value) unsentQuestions.set(meetingId, value)
      else unsentQuestions.delete(meetingId)
      return value
    })
  // 'ask' for a new question, or the id of a failed one to ask again.
  const [confirming, setConfirming] = useState<'ask' | number | null>(null)
  const [acceptedHosts, setAcceptedHosts] = useState(storedHosts)
  const [problem, setProblem] = useState<string | null>(null)
  const field = useRef<HTMLTextAreaElement>(null)
  const panel = useRef<HTMLElement>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const anchor = useRef<HTMLDivElement>(null)
  const headingId = useId()
  const reasonId = useId()

  const data = thread.data
  const questions = data?.questions ?? []
  const pending = questions.some((q) => q.state === 'pending') || ask.isPending || retry.isPending
  const announcement = useAnswerAnnouncement(questions)
  const reason = data && !data.can_ask && !pending ? reasonText(data.reason ?? 'Not possible now.') : null
  const question = text.trim()
  const blocked = !data?.can_ask || pending || question === '' || question.length > MAX_QUESTION_CHARS
  const target = data ? threadTarget(data, engines) : null

  const loaded = data != null
  useKeptAtBottom(scroll, loaded, questions, ask.isPending ? ask.variables.question : null)

  useEffect(() => {
    if (loaded && !leaving) field.current?.focus()
  }, [loaded, leaving])

  // A click on the page closes it, also when it stands beside the page.
  const onCloseRef = useRef(onClose)
  useEffect(() => {
    onCloseRef.current = onClose
  })
  useEffect(() => {
    const onDown = (event: PointerEvent) => {
      if (!(event.target instanceof Element) || panel.current?.contains(event.target)) return
      // The toggles act on their own click, and the handle beside the panel resizes it.
      if (event.target.closest(`#${ASK_TOGGLE_ID}, #${TRANSCRIPT_TOGGLE_ID}, [role="separator"]`)) return
      onCloseRef.current()
    }
    document.addEventListener('pointerdown', onDown)
    return () => document.removeEventListener('pointerdown', onDown)
  }, [])
  const close = () => {
    onClose()
    document.getElementById(ASK_TOGGLE_ID)?.focus()
  }

  const submit = (acknowledged = false) => {
    if (blocked) return
    if (!acknowledged && needsConsent(threadTarget(data, engines), acceptedHosts, kept)) {
      setConfirming('ask')
      return
    }
    setProblem(null)
    // Shown in the thread at once; given back to the field if it could not be sent.
    setText('')
    ask.mutate({ question, engine: data.engine }, {
      onError: (e) => {
        setText((now) => now || question)
        setProblem(`The question was not sent: ${errorText(e)}`)
      },
    })
  }

  const askAgain = (q: Question, acknowledged = false) => {
    if (!data) return
    if (!acknowledged && needsConsent(retryTarget(q, data, engines), acceptedHosts, kept)) {
      setConfirming(q.id)
      return
    }
    setProblem(null)
    retry.mutate(q.id, { onError: (e) => setProblem(`Not retried: ${errorText(e)}`) })
  }

  const accept = (host: string) => {
    setAcceptedHosts(acceptHost(host))
    setConfirming(null)
    field.current?.focus()
  }

  const retryConsent = (q: Question): Consent | null => {
    if (!data) return null
    const shown = retryTarget(q, data, engines)
    return {
      name: shown.name,
      notice: sentText(data, shown, kept),
      onContinue: () => {
        accept(shown.host)
        askAgain(q, true)
      },
    }
  }

  return (
    <aside
      ref={panel}
      className={cx(drawer.drawer, leaving && drawer.leaving)}
      aria-labelledby={headingId}
      aria-hidden={leaving || undefined}
      inert={leaving}
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || event.defaultPrevented || !overlay) return
        event.preventDefault()
        close()
      }}
    >
      <div className={drawer.header}>
        <h2 id={headingId} className={drawer.title}>
          Ask
        </h2>
        {questions.length > 0 && (
          <span className={cx(drawer.count, 'num')}>
            {questions.length} {questions.length === 1 ? 'question' : 'questions'}
          </span>
        )}
        <button type="button" className={cx(drawer.close, 'press')} aria-label="Close Ask" onClick={close}>
          <Icon name="close" size={15} />
        </button>
      </div>
      {thread.isPending ? (
        <div className={styles.scroll}>
          <Loading label="Loading the questions" />
        </div>
      ) : thread.isError || !data ? (
        <div className={styles.scroll}>
          <ErrorState title="The questions could not be loaded" error={thread.error} onRetry={() => void thread.refetch()} />
        </div>
      ) : (
        <>
          <div ref={scroll} className={styles.scroll}>
            <p className={styles.intro}>Answers come only from this meeting: its transcript, your notes and the summary.</p>

            {questions.length === 0 && !ask.isPending && data.can_ask && (
              <div className={styles.examples}>
                <p className={styles.examplesLabel}>For example</p>
                {EXAMPLES.map((example) => (
                  <button
                    key={example}
                    type="button"
                    className={cx(styles.example, 'press')}
                    onClick={() => {
                      setText(example)
                      field.current?.focus()
                    }}
                  >
                    {example}
                  </button>
                ))}
              </div>
            )}

            {(questions.length > 0 || ask.isPending) && (
              <ol className={styles.thread} aria-label="Questions and answers">
                {questions.map((q) => (
                  <Exchange
                    key={q.id}
                    question={q}
                    retrying={retry.isPending && retry.variables === q.id}
                    queueBusy={queueBusy}
                    engineLabel={engineName(q.asked_engine ?? data.engine, findEngine(engines, q.asked_engine ?? data.engine))}
                    consent={confirming === q.id ? retryConsent(q) : null}
                    onCancelRetry={() => setConfirming(null)}
                    onRetry={() => askAgain(q)}
                    onDelete={() => remove.mutate(q.id, { onError: (e) => setProblem(`Not deleted: ${errorText(e)}`) })}
                    onOpenLine={onOpenLine}
                  />
                ))}
                {ask.isPending && (
                  <li className={styles.exchange}>
                    <p className={styles.question}>{ask.variables.question}</p>
                    <p className={styles.working}>Sending the question…</p>
                  </li>
                )}
              </ol>
            )}

            <div className="visually-hidden" aria-live="polite">
              {announcement}
            </div>
          </div>

          <form
            className={styles.composer}
            onSubmit={(event) => {
              event.preventDefault()
              submit()
            }}
          >
            <label htmlFor={ASK_FIELD_ID} className="visually-hidden">
              Ask about this meeting
            </label>
            <div className={styles.row}>
              <textarea
                ref={field}
                id={ASK_FIELD_ID}
                className={styles.field}
                rows={1}
                value={text}
                maxLength={MAX_QUESTION_CHARS}
                placeholder={data.can_ask || pending ? 'Ask about this meeting' : 'Nothing to ask about yet'}
                aria-describedby={reason ? reasonId : undefined}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                    event.preventDefault()
                    submit()
                  }
                }}
              />
              <div className={cx(floating.anchor, styles.send)} ref={anchor}>
                <Button type="submit" variant="primary" aria-disabled={blocked ? true : undefined}>
                  Send
                </Button>
                {confirming === 'ask' && target && (
                  <Popover
                    label={`Ask ${target.name}?`}
                    anchor={anchor}
                    trigger={field}
                    align="end"
                    className={styles.above}
                    onClose={() => setConfirming(null)}
                  >
                    <CloudConsent
                      name={target.name}
                      notice={sentText(data, target, kept)}
                      onCancel={() => {
                        setConfirming(null)
                        field.current?.focus()
                      }}
                      onContinue={() => {
                        accept(target.host)
                        submit(true)
                      }}
                    />
                  </Popover>
                )}
              </div>
            </div>
            {reason && (
              <p id={reasonId} className={styles.muted}>
                {reason}
              </p>
            )}
            {problem && (
              <p className={styles.error} role="alert">
                {problem}
              </p>
            )}
          </form>
        </>
      )}
    </aside>
  )
}

interface ExchangeProps {
  question: Question
  retrying: boolean
  queueBusy: boolean
  engineLabel: string
  /** The cloud consent for asking again, shown over Retry; given the way to close it. */
  consent: Consent | null
  onCancelRetry: () => void
  onRetry: () => void
  onDelete: () => void
  onOpenLine: (segmentId: number) => void
}

function Exchange({ question: q, retrying, queueBusy, engineLabel, consent, onCancelRetry, onRetry, onDelete, onOpenLine }: ExchangeProps) {
  const [copied, setCopied] = useState(false)
  const retryAnchor = useRef<HTMLDivElement>(null)
  const retryButton = useRef<HTMLButtonElement>(null)
  const closeConsent = () => {
    onCancelRetry()
    retryButton.current?.focus()
  }
  useEffect(() => {
    if (!copied) return
    const timer = window.setTimeout(() => setCopied(false), FLASH_MS)
    return () => window.clearTimeout(timer)
  }, [copied])

  const copy = (markdown: string) => {
    navigator.clipboard.writeText(markdown).then(
      () => setCopied(true),
      () => setCopied(false),
    )
  }

  return (
    <li className={styles.exchange}>
      <p className={styles.question}>{q.question}</p>
      {q.state === 'pending' && <AnswerProgress question={q} retrying={retrying} queueBusy={queueBusy} engineLabel={engineLabel} />}
      {q.state === 'failed' && (
        <div className={styles.failed}>
          <p>{q.error ?? 'The question could not be answered.'}</p>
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
                <Popover label={`Ask ${consent.name}?`} anchor={retryAnchor} trigger={retryButton} align="start" className={styles.above} onClose={onCancelRetry}>
                  <CloudConsent {...consent} onCancel={closeConsent} />
                </Popover>
              )}
            </div>
            <Button icon="trash" size="sm" variant="ghost" onClick={onDelete} aria-label="Delete this question">
              Delete
            </Button>
          </div>
        </div>
      )}
      {q.state === 'answered' && q.answer_markdown != null && (
        <div className={styles.answer}>
          <MarkdownView text={q.answer_markdown} />
          {q.citations.length > 0 && (
            <div className={styles.citations}>
              {q.citations.map((line) => (
                <button
                  key={line.segment_id}
                  type="button"
                  className={cx(styles.chipLine, 'num', 'press')}
                  aria-label={`Open the transcript at ${formatTimestamp(line.start_ms)}`}
                  title={line.speaker ? `${line.speaker}: ${line.text}` : line.text}
                  onClick={() => onOpenLine(line.segment_id)}
                >
                  {formatTimestamp(line.start_ms)}
                </button>
              ))}
            </div>
          )}
          <div className={styles.byline}>
            <span>{q.partial ? 'From parts of the transcript: the meeting is too long to send whole.' : ''}</span>
            <span className={styles.actions}>
              <Button size="sm" variant="ghost" onClick={() => copy(q.answer_markdown ?? '')} aria-label="Copy this answer">
                {copied ? 'Copied' : 'Copy'}
              </Button>
              <Button size="sm" variant="ghost" onClick={onDelete} aria-label="Delete this question">
                Delete
              </Button>
            </span>
          </div>
        </div>
      )}
    </li>
  )
}

interface Consent {
  name: string
  notice: string
  onContinue: () => void
}

/** Asks before a question leaves the PC: once per host, and once more for a meeting kept here so far. */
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

/**
 * What answering is doing now, as one line. It is one request to the engine, with no tools: the
 * meeting is read and the question sent, then the engine writes. The seconds show the wait still moves.
 */
function AnswerProgress({ question: q, retrying, queueBusy, engineLabel }: { question: Question; retrying: boolean; queueBusy: boolean; engineLabel: string }) {
  const running = q.job_state === 'running'
  const writing = running && (q.job_progress ?? 0) >= 0.1
  // Between polls a queued one just starts, so waiting is only told when something else runs.
  const waiting = !running && queueBusy && !retrying
  const [key, label] = waiting
    ? ['wait', 'Waiting for other work to finish']
    : writing
      ? ['write', `${engineLabel} is writing the answer`]
      : ['read', 'Reading the meeting']
  return (
    <p className={styles.step} role="status" aria-label="Answering">
      <span className={styles.stepMark} aria-hidden="true" />
      {label}
      <Elapsed key={key} />
    </p>
  )
}

/** Seconds on screen, shown from the third so a quick step does not flicker a number. */
function Elapsed() {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    const timer = window.setInterval(() => setSeconds((n) => n + 1), 1000)
    return () => window.clearInterval(timer)
  }, [])
  // Hidden from the status line, which would otherwise be read out every second.
  return seconds >= 3 ? (
    <span className={styles.stepTime} aria-hidden="true">
      {seconds} s
    </span>
  ) : null
}

/** Where a question would go: the engine's name, where its text goes, and the host to agree to. */
interface Target {
  engine: EngineName
  isLocal: boolean
  host: string
  name: string
  destination: string | null
}

function threadTarget(data: QuestionThread, engines: readonly EngineStatus[] | undefined): Target {
  return { engine: data.engine, isLocal: data.is_local, host: hostKey(data), name: engineName(data.engine, findEngine(engines, data.engine)), destination: data.destination }
}

/** A retry asks the engine of the failed try again, which can differ from the meeting's engine now. */
function retryTarget(q: Question, data: QuestionThread, engines: readonly EngineStatus[] | undefined): Target {
  const engine: EngineName | null | undefined = q.asked_engine
  if (engine == null || engine === data.engine) return threadTarget(data, engines)
  const status = findEngine(engines, engine)
  // Until the engines have loaded, where it goes is unknown, so it counts as the cloud.
  return {
    engine,
    isLocal: status?.is_local ?? false,
    host: hostKey({ host: status?.host, engine }),
    name: engineName(engine, status),
    destination: status?.destination ?? null,
  }
}

const needsConsent = (target: Target, accepted: readonly string[], kept: readonly string[]) =>
  !target.isLocal && mustAsk(target.host, target.engine, accepted, kept)

/** What leaves the PC, in words: only the parts a question would really send. */
function sentText(data: QuestionThread, { engine, destination }: Target, kept: readonly string[]): string {
  const parts = ['the question', data.own_note ? 'your notes' : null, data.has_summary ? 'the summary' : null, data.has_transcript ? 'the transcript' : null].filter(
    (p) => p != null,
  )
  const list = parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1) ?? ''}` : (parts[0] ?? '')
  const before = kept.includes(engine) ? `${KEPT_UNTIL_NOW} ` : ''
  return `${before}${list.charAt(0).toUpperCase()}${list.slice(1)} are sent to ${destination ?? 'the engine\'s service'} to answer it.`
}

/** Says once, politely, that an answer arrived or failed; never the answer itself, which can be long. */
function useAnswerAnnouncement(questions: readonly Question[]): string {
  const seen = useRef<Map<number, Question['state']> | null>(null)
  const [message, setMessage] = useState('')
  useEffect(() => {
    const before = seen.current
    seen.current = new Map(questions.map((q) => [q.id, q.state]))
    if (!before) return
    const settled = questions.filter((q) => before.get(q.id) === 'pending' && q.state !== 'pending')
    const last = settled.at(-1)
    if (last) setMessage(last.state === 'answered' ? 'Answer ready.' : 'The question could not be answered.')
    // Emptied while a question waits, so the same words are a change, and so announced, next time.
    else if (questions.some((q) => q.state === 'pending' && before.get(q.id) !== 'pending')) setMessage('')
  }, [questions])
  return message
}

/** Follows the thread to its end when it grows, unless the person scrolled up to read. */
function useKeptAtBottom(pageRef: RefObject<HTMLElement | null>, loaded: boolean, questions: readonly Question[], asking: string | null) {
  const atBottom = useRef(true)
  // The scroller only exists once the thread has loaded.
  useEffect(() => {
    const page = pageRef.current
    if (!page) return
    const onScroll = () => {
      atBottom.current = page.scrollHeight - page.scrollTop - page.clientHeight < 80
    }
    page.addEventListener('scroll', onScroll, { passive: true })
    return () => page.removeEventListener('scroll', onScroll)
  }, [pageRef, loaded])
  const shape = questions.map((q) => `${q.id}:${q.state}`).join(',') + (asking ? '+' : '')
  useLayoutEffect(() => {
    const page = pageRef.current
    if (page && (atBottom.current || asking)) page.scrollTop = page.scrollHeight
  }, [shape, pageRef, asking])
}

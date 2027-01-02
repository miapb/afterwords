import { useEffect, useRef, useState, type ReactNode } from 'react'
import { errorText } from '../../api/errors'
import { useAnswerCall, useLeaveMeeting, useLiveState, useRecordingControls } from '../../api/queries'
import type { CalendarMeeting, CallQuestion as Question } from '../../api/types'
import { useTheme } from '../../app/useTheme'
import { Icon } from '../../components/Icon'
import { LogoMark } from '../../components/LogoMark'
import { cx } from '../../lib/cx'
import { useRecordingNotice } from '../../lib/recordingNotice'
import { markOthersTold } from '../../lib/toldOthers'
import { fitQuestion } from '../../shell/shell'
import styles from './CallQuestion.module.css'

/** The question about a call, or about a meeting without one: a small window on top of other apps in the recorder's colours. */
export function CallQuestion() {
  useTheme()
  const question = useLiveState().snapshot?.call_question
  const content = useRef<HTMLDivElement>(null)
  const shown = question != null
  // The window is as high as what it holds, also with larger text.
  useEffect(() => {
    const element = content.current
    if (!element || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(() => void fitQuestion(element.offsetHeight * window.devicePixelRatio))
    observer.observe(element)
    return () => observer.disconnect()
  }, [shown])
  if (!question) return null
  return (
    <div ref={content} className={styles.question}>
      {asked(question)}
    </div>
  )
}

function asked({ kind, call_id: callId, program, calendar_meeting: planned }: Question) {
  if (kind === 'meeting') return planned && <Meeting key={planned.id} meeting={planned} />
  if (callId === null || program === null) return null
  if (kind === 'stop') return <Stop key={`stop ${String(callId)}`} callId={callId} program={program} />
  return <Record key={callId} callId={callId} program={program} planned={planned ?? null} />
}

interface AskProps {
  /** What a screen reader hears: the card itself has hardly any words. */
  title: string
  text: string
  error: Error | null
  /** What stands above the card while it is open. */
  above?: ReactNode
  /** The first button is the yes. */
  children: ReactNode
  onEscape: () => void
}

/** What the questions look like. */
function Ask({ title, text, error, above, children, onEscape }: AskProps) {
  return (
    <div
      className={styles.ask}
      role="alertdialog"
      aria-labelledby="call-title"
      aria-describedby="call-text"
      onKeyDown={(e) => {
        if (e.key === 'Escape') onEscape()
      }}
    >
      {/* The window does not take the focus, so a screen reader is told that it is there. */}
      <div role="alert">
        <h1 id="call-title" className="visually-hidden">
          {title}
        </h1>
        <p id="call-text" className="visually-hidden">
          {text}
        </p>
        {error && <p className={cx(styles.above, styles.error)}>{errorText(error)}</p>}
      </div>
      {above}
      <div className={styles.card} data-tauri-drag-region>
        <LogoMark className={styles.logo} />
        {children}
      </div>
    </div>
  )
}

function Stop({ callId, program }: { callId: number; program: string }) {
  const { stop } = useRecordingControls()
  const answer = useAnswerCall()
  // A button that waits keeps the focus: `disabled` would drop it.
  const busy = stop.isPending || stop.isSuccess || answer.isPending || answer.isSuccess
  const keep = () => {
    if (!busy) answer.mutate({ callId, answer: 'keep_recording' })
  }
  return (
    <Ask title="Stop recording?" text={`The call in ${program} seems to be over.`} error={stop.error ?? answer.error} onEscape={keep}>
      <span className={styles.name} data-tauri-drag-region>
        Call over?
      </span>
      <button
        type="button"
        className={cx(styles.yes, 'press')}
        aria-disabled={busy}
        onClick={() => {
          if (!busy) stop.mutate()
        }}
      >
        <Icon name="stop" size={12} />
        Stop recording
      </button>
      <button type="button" className={cx(styles.small, 'press')} aria-label="Keep recording" title="Keep recording" aria-disabled={busy} onClick={keep}>
        <Icon name="close" size={14} />
      </button>
    </Ask>
  )
}

/** A meeting in the calendar has started and nobody is on a call, as in a room. */
function Meeting({ meeting }: { meeting: CalendarMeeting }) {
  const { start } = useRecordingControls()
  const leave = useLeaveMeeting()
  const busy = start.isPending || start.isSuccess || leave.isPending || leave.isSuccess
  const no = () => {
    if (!busy) leave.mutate(meeting.id)
  }
  return (
    <Ask title="Start recording with AfterWords?" text={`${meeting.title} has started.`} error={start.error ?? leave.error} onEscape={no}>
      <span className={styles.name} title={meeting.title} data-tauri-drag-region>
        {meeting.title}
      </span>
      <button
        type="button"
        className={cx(styles.yes, 'press')}
        aria-disabled={busy}
        onClick={() => {
          if (!busy) start.mutate({ calendar_meeting_id: meeting.id })
        }}
      >
        <span className={styles.dot} aria-hidden="true" />
        Start recording
      </button>
      <button type="button" className={cx(styles.small, 'press')} aria-label="Not now" title="Not now" aria-disabled={busy} onClick={no}>
        <Icon name="close" size={14} />
      </button>
    </Ask>
  )
}

function Record({ callId, program, planned }: { callId: number; program: string; planned: CalendarMeeting | null }) {
  const { start } = useRecordingControls()
  const answer = useAnswerCall()
  const [more, setMore] = useState(false)
  const [copied, setCopied] = useState('')
  const { copy: copyNotice } = useRecordingNotice()
  const moreButton = useRef<HTMLButtonElement>(null)
  const firstChoice = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (more) firstChoice.current?.focus()
  }, [more])
  // The reminder on the page of the recording would ask for what is done already.
  const told = useRef(false)
  const record = () => {
    if (busy) return
    start.mutateAsync({ call_id: callId, ...(planned && { calendar_meeting_id: planned.id }) }).then(
      ({ meeting_id }) => {
        if (told.current && meeting_id != null) markOthersTold(meeting_id)
      },
      // The card shows what went wrong.
      () => undefined,
    )
  }
  const toggle = () => {
    setMore(!more)
    setCopied('')
  }
  const busy = start.isPending || start.isSuccess || answer.isPending || answer.isSuccess
  const no = (how: 'not_now' | 'never') => {
    if (!busy) answer.mutate({ callId, answer: how })
  }
  const copy = () => {
    copyNotice().then(
      () => {
        told.current = true
        setCopied('Copied. Paste it into the call chat.')
      },
      () => setCopied('Not copied. Try again.'),
    )
  }
  return (
    <Ask
      title="Start recording with AfterWords?"
      text={planned ? `${planned.title}. ${program} is using the microphone.` : `${program} is using the microphone.`}
      error={start.error ?? answer.error}
      onEscape={() => {
        if (more) {
          toggle()
          moreButton.current?.focus()
        } else no('not_now')
      }}
      above={
        more && (
          <div id="call-more" className={cx(styles.above, styles.more)}>
            <button ref={firstChoice} type="button" className={styles.choice} onClick={copy}>
              Copy recording notice
            </button>
            <button type="button" className={styles.choice} aria-disabled={busy} onClick={() => no('never')}>
              Never ask for {program}
            </button>
            <p className={styles.status} role="status">
              {copied}
            </p>
          </div>
        )
      }
    >
      <span className={styles.name} title={planned?.title} data-tauri-drag-region>
        {planned?.title ?? 'AfterWords'}
      </span>
      <button
        type="button"
        className={cx(styles.yes, 'press')}
        aria-disabled={busy}
        onClick={record}
      >
        <span className={styles.dot} aria-hidden="true" />
        Start recording
      </button>
      <button
        ref={moreButton}
        type="button"
        className={cx(styles.small, 'press')}
        aria-label="More"
        title={more ? undefined : 'More'}
        aria-expanded={more}
        aria-controls={more ? 'call-more' : undefined}
        onClick={toggle}
      >
        <Icon name="more" size={16} />
      </button>
      <button type="button" className={cx(styles.small, 'press')} aria-label="Not now" title="Not now" aria-disabled={busy} onClick={() => no('not_now')}>
        <Icon name="close" size={14} />
      </button>
    </Ask>
  )
}

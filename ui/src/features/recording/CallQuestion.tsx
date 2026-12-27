import { useEffect, useRef, useState, type ReactNode } from 'react'
import { errorText } from '../../api/errors'
import { useAnswerCall, useLiveState, useRecordingControls } from '../../api/queries'
import { useTheme } from '../../app/useTheme'
import { Button } from '../../components/Button'
import { copyRecordingNotice } from '../../lib/recordingNotice'
import { useStoredFlag } from '../../lib/useStoredFlag'
import { fitQuestion } from '../../shell/shell'
import styles from './CallQuestion.module.css'

/** Set once somebody has answered: the line about what the app looks at is for the first question. */
const EXPLAINED_KEY = 'meetingnotes.callsExplained'

/** The question about a call, as a small window of its own on top of other apps. */
export function CallQuestion() {
  useTheme()
  const question = useLiveState().snapshot?.call_question
  const card = useRef<HTMLDivElement>(null)
  const shown = question != null
  // The window is as high as what it holds, also with larger text.
  useEffect(() => {
    const element = card.current
    if (!element || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(() => void fitQuestion(element.offsetHeight * window.devicePixelRatio))
    observer.observe(element)
    return () => observer.disconnect()
  }, [shown])
  if (!question) return null
  return (
    <div ref={card} className={styles.card} data-tauri-drag-region>
      {question.kind === 'stop' ? (
        <Stop key={`stop ${question.call_id}`} callId={question.call_id} program={question.program} />
      ) : (
        <Record key={question.call_id} callId={question.call_id} program={question.program} />
      )}
    </div>
  )
}

interface AskProps {
  title: string
  text: string
  error: Error | null
  /** The first button is the yes. */
  children: ReactNode
  onEscape: () => void
}

/** What both questions look like. */
function Ask({ title, text, error, children, onEscape }: AskProps) {
  return (
    <div
      role="alertdialog"
      aria-labelledby="call-title"
      aria-describedby="call-text"
      onKeyDown={(e) => {
        if (e.key === 'Escape') onEscape()
      }}
      data-tauri-drag-region
    >
      {/* The window does not take the focus, so a screen reader is told that it is there. */}
      <div role="alert" data-tauri-drag-region>
        <h1 id="call-title" className={styles.title} data-tauri-drag-region>
          {title}
        </h1>
        <p id="call-text" className={styles.text} data-tauri-drag-region>
          {text}
        </p>
        {error && <p className={styles.error}>{errorText(error)}</p>}
      </div>
      {children}
    </div>
  )
}

function Stop({ callId, program }: { callId: number; program: string }) {
  const { stop } = useRecordingControls()
  const answer = useAnswerCall()
  const busy = stop.isPending || stop.isSuccess || answer.isPending || answer.isSuccess
  const keep = () => {
    if (!busy) answer.mutate({ callId, answer: 'keep_recording' })
  }
  return (
    <Ask title="Stop recording?" text={`The call in ${program} seems to be over.`} error={stop.error ?? answer.error} onEscape={keep}>
      <div className={styles.buttons} data-tauri-drag-region>
        <Button
          variant="primary"
          aria-disabled={busy}
          onClick={() => {
            if (!busy) stop.mutate()
          }}
        >
          Stop
        </Button>
        <Button aria-disabled={busy} onClick={keep}>
          Keep recording
        </Button>
      </div>
    </Ask>
  )
}

function Record({ callId, program }: { callId: number; program: string }) {
  const { start } = useRecordingControls()
  const answer = useAnswerCall()
  const [explained, setExplained] = useStoredFlag(EXPLAINED_KEY, false)
  // Stays until this question is gone, so the buttons don't move under the pointer.
  const [explain] = useState(!explained)
  const [copied, setCopied] = useState('')
  const busy = start.isPending || start.isSuccess || answer.isPending || answer.isSuccess
  const error = start.error ?? answer.error
  // A button that waits keeps the focus: `disabled` would drop it.
  const press = (action: () => void) => {
    if (busy) return
    setExplained(true)
    action()
  }
  const notNow = () => press(() => answer.mutate({ callId, answer: 'not_now' }))
  const copy = () => {
    copyRecordingNotice().then(
      () => setCopied('Copied. Paste it into the call chat.'),
      () => setCopied('Not copied. Try again.'),
    )
  }
  return (
    <Ask
      title="Record this meeting?"
      text={`${program} is using the microphone.${explain ? ' AfterWords only sees which program does, and hears nothing until you record.' : ''}`}
      error={error}
      onEscape={notNow}
    >
      <div className={styles.buttons} data-tauri-drag-region>
        <Button variant="primary" aria-disabled={busy} onClick={() => press(() => start.mutate(undefined))}>
          Record
        </Button>
        <Button aria-disabled={busy} onClick={notNow}>
          Not now
        </Button>
      </div>
      <div className={styles.more} data-tauri-drag-region>
        <button type="button" className={styles.link} onClick={copy}>
          Copy recording notice
        </button>
        <button type="button" className={styles.link} aria-disabled={busy} onClick={() => press(() => answer.mutate({ callId, answer: 'never' }))}>
          Never ask for {program}
        </button>
      </div>
      <p className={styles.status} role="status">
        {copied}
      </p>
    </Ask>
  )
}

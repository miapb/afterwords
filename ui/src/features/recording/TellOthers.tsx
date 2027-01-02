import { useEffect, useRef, useState } from 'react'
import { Button } from '../../components/Button'
import { Icon } from '../../components/Icon'
import { cx } from '../../lib/cx'
import { NOTICE_COPIED, useRecordingNotice } from '../../lib/recordingNotice'
import { markOthersTold, useOthersTold } from '../../lib/toldOthers'
import styles from './TellOthers.module.css'

interface Props {
  meetingId: number
  onCopied: () => void
  /** What went wrong with the copy, or null to take an earlier message away. */
  onError: (message: string | null) => void
  /** Where focus goes when the line goes away while it has the focus. */
  focusAfter: () => void
}

/** One line on the page of a running recording: tell the others, with the notice to paste in the call's chat. */
export function TellOthers({ meetingId, onCopied, onError, focusAfter }: Props) {
  const told = useOthersTold(meetingId)
  const { notice, service, copy: copyNotice } = useRecordingNotice()
  const line = useRef<HTMLDivElement>(null)
  // The text comes a moment after its place, or a screen reader would not read it out by itself.
  const [placed, setPlaced] = useState(false)
  useEffect(() => {
    const timer = window.setTimeout(() => setPlaced(true))
    return () => window.clearTimeout(timer)
  }, [])
  const [copied, setCopied] = useState(false)

  const putAway = () => {
    if (line.current?.contains(document.activeElement)) focusAfter()
    markOthersTold(meetingId)
  }
  const close = () => {
    onError(null)
    putAway()
  }
  const copy = () => {
    onError(null)
    copyNotice().then(
      () => {
        putAway()
        setCopied(true)
        onCopied()
      },
      () => onError('Not copied: the clipboard could not be written.'),
    )
  }
  if (told) {
    return (
      <p className="visually-hidden" role="status">
        {copied && NOTICE_COPIED}
      </p>
    )
  }
  return (
    <div ref={line} className={styles.line}>
      <p className={styles.text} role="status">
        {placed && `Tell the others that you record${service ? `, and that ${service.name} gets the sound` : ''}`}
      </p>
      <Button size="sm" title={notice} onClick={copy}>
        Copy notice
      </Button>
      <button type="button" className={cx(styles.close, 'press')} aria-label="Close the reminder" title="Close" onClick={close}>
        <Icon name="close" size={14} />
      </button>
    </div>
  )
}

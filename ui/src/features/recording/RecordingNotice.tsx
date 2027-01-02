import { useState } from 'react'
import { Button } from '../../components/Button'
import { useRecordingNotice } from '../../lib/recordingNotice'
import styles from './RecordingNotice.module.css'

/** The consent tip in Settings, with a sentence to paste into an invitation or the call chat. */
export function RecordingNotice() {
  const [status, setStatus] = useState('')
  const { notice, copy: copyNotice } = useRecordingNotice()
  const copy = () => {
    copyNotice().then(
      () => setStatus('Copied'),
      () => setStatus('Not copied: the clipboard could not be written.'),
    )
  }
  return (
    <div className={styles.notice}>
      <p className={styles.text}>
        <strong>Before you record:</strong> tell the others in the meeting, for example in the invitation or the
        call chat. For work meetings, check what your employer allows, both for recording and for sending
        sound or text to a service outside this PC.
      </p>
      <blockquote className={styles.quote}>{notice}</blockquote>
      <div className={styles.actions}>
        <Button size="sm" onClick={copy}>
          Copy notice
        </Button>
        <span className={styles.status} role="status">
          {status}
        </span>
      </div>
    </div>
  )
}

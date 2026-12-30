import { useEffect, useRef, type RefObject } from 'react'
import { useMeeting } from '../../api/queries'
import { Button } from '../../components/Button'
import { Icon } from '../../components/Icon'
import { cx } from '../../lib/cx'
import styles from './NotesPanel.module.css'
import { NotesSection } from './NotesSection'
import drawer from './TranscriptDrawer.module.css'
import { NOTES_TOGGLE_ID } from './transcriptToggle'

interface Props {
  meetingId: number
  /** Closed, and on its way out: seen, but no longer there to use. */
  leaving: boolean
  /** Over the page instead of beside it. */
  overlay: boolean
  /** The Notes button opened it, so the text gets the focus, once. */
  focusFirstRef: RefObject<boolean>
  onClose: () => void
  /** Opens the form for notes someone else took. */
  onAddOthersNotes: () => void
}

/**
 * Your own notes beside the page, in the place Ask and the transcript also have. A click on the page leaves them
 * open, unlike those: people look something up there while they write.
 */
export function NotesPanel({ meetingId, leaving, overlay, focusFirstRef, onClose, onAddOthersNotes }: Props) {
  const detail = useMeeting(meetingId).data
  const panel = useRef<HTMLElement>(null)
  useEffect(() => {
    const text = panel.current?.querySelector('textarea')
    if (!text || leaving || !focusFirstRef.current) return
    focusFirstRef.current = false
    text.focus({ preventScroll: true })
    text.setSelectionRange(text.value.length, text.value.length)
  }, [focusFirstRef, leaving])
  const close = () => {
    onClose()
    document.getElementById(NOTES_TOGGLE_ID)?.focus()
  }
  if (!detail) return null
  return (
    <aside
      ref={panel}
      className={cx(drawer.drawer, leaving && drawer.leaving)}
      aria-label="Notes"
      inert={leaving}
      onKeyDown={(event) => {
        // A picture shown large closes by itself.
        if (event.key !== 'Escape' || event.defaultPrevented || !overlay || (event.target as Element).closest('dialog')) return
        event.preventDefault()
        close()
      }}
    >
      <button type="button" className={cx(drawer.close, styles.close, 'press')} aria-label="Close notes" data-close onClick={close}>
        <Icon name="close" size={16} />
      </button>
      <div className={styles.scroll} data-notes-scroll>
        <NotesSection meetingId={meetingId} saved={detail.note} recording={false} />
      </div>
      {detail.meeting.recorded && detail.comparison == null && !detail.other_notes?.length && (
        <div className={styles.others}>
          <p>Did someone else take notes too?</p>
          <Button size="sm" onClick={onAddOthersNotes}>
            Add someone’s notes
          </Button>
        </div>
      )}
    </aside>
  )
}

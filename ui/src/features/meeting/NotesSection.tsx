import { useCallback, useEffect, useId, useLayoutEffect, useRef, type Ref } from 'react'
import { errorText } from '../../api/errors'
import { usePictureActions } from '../../api/queries'
import { cx } from '../../lib/cx'
import { pastedPictures } from '../../lib/pictures'
import { useSaveAnnouncement } from '../../lib/useSaveAnnouncement'
import { NotePictures } from './NotePictures'
import styles from './NotesSection.module.css'
import { useNoteDraft, useNoteDrafts } from './noteDraftsContext'

interface Props {
  meetingId: number
  /** The note as the service has it. A draft not yet saved is shown instead. */
  saved: string
  recording: boolean
  ref?: Ref<HTMLElement>
}

/** Where somebody was writing when the notes left the page, for the notes that take their place at once. */
let writing: { meetingId: number; start: number; end: number } | null = null

/** After Stop the notes move from the page to the panel beside it, under the hands of the one who writes. */
function useKeptCaret(meetingId: number) {
  const ref = useRef<HTMLTextAreaElement>(null)
  useLayoutEffect(() => {
    const text = ref.current
    if (!text) return
    if (writing?.meetingId === meetingId) {
      text.focus({ preventScroll: true })
      text.setSelectionRange(writing.start, writing.end)
      // Long notes start at their top there. About where the cursor is, in the middle.
      const panel = text.closest('[data-notes-scroll]')
      if (panel) panel.scrollTop = (writing.end / Math.max(1, text.value.length)) * text.offsetHeight - panel.clientHeight / 2
      writing = null
    }
    return () => {
      if (document.activeElement !== text) return
      writing = { meetingId, start: text.selectionStart, end: text.selectionEnd }
      queueMicrotask(() => {
        writing = null
      })
    }
  }, [meetingId])
  return ref
}

export function NotesSection({ meetingId, saved, recording, ref }: Props) {
  const drafts = useNoteDrafts()
  const draft = useNoteDraft(meetingId)
  const status = draft?.status ?? 'saved'
  const announcement = useSaveAnnouncement(status)
  const headingId = useId()
  const editor = useKeptCaret(meetingId)
  const pictures = usePictureActions(meetingId)
  const focusText = useCallback(() => editor.current?.focus({ preventScroll: true }), [editor])

  // Leaving the meeting saves at once; the draft keeps saving in the background.
  useEffect(() => () => void drafts.flush(meetingId), [drafts, meetingId])

  return (
    <section ref={ref} className={cx(styles.section, recording && styles.live)} aria-labelledby={headingId}>
      <h2 id={headingId} className={styles.heading}>
        Your notes
      </h2>
      <textarea
        ref={editor}
        className={styles.editor}
        aria-labelledby={headingId}
        value={draft?.text ?? saved}
        spellCheck
        placeholder={recording ? 'Points to raise, decisions you want in the summary' : 'Nothing written for this meeting'}
        onChange={(e) => drafts.edit(meetingId, e.target.value)}
        onBlur={() => void drafts.flush(meetingId)}
        onPaste={(e) => {
          const files = pastedPictures(e.clipboardData)
          if (files.length === 0) return
          e.preventDefault()
          for (const file of files) pictures.add.mutate(file)
        }}
      />
      <NotePictures meetingId={meetingId} actions={pictures} focusText={focusText} />
      {status === 'failed' && (
        <p className={styles.failure}>
          {errorText(draft?.error)} Your text is kept here and saving is tried again every few seconds.
        </p>
      )}
      <span className="visually-hidden" role="status">
        {announcement}
      </span>
    </section>
  )
}

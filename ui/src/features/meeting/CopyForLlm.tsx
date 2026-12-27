import { useEffect, useState, type RefObject } from 'react'
import { errorText } from '../../api/errors'
import { useExportText } from '../../api/queries'
import type { ExportPart, MeetingDetail } from '../../api/types'
import { Button } from '../../components/Button'
import { Checkbox } from '../../components/Checkbox'
import { Popover } from '../../components/Popover'
import { useStoredFlag } from '../../lib/useStoredFlag'
import { saveTypedText, useCombinedDrafts } from './combinedDraftsContext'
import { useNoteDrafts } from './noteDraftsContext'
import styles from './CopyForLlm.module.css'

/** Past this, some chat apps cut a paste or turn it into a file, and it fills much of a small model's context. */
export const LONG_COPY_CHARS = 50_000

const PARTS: { part: ExportPart; label: string }[] = [
  { part: 'summary', label: 'Summary' },
  { part: 'combined', label: 'Combined summary' },
  { part: 'notes', label: 'My notes' },
  { part: 'other_notes', label: 'Notes from others' },
  { part: 'transcript', label: 'Transcript' },
]

/** The parts this meeting can have: a meeting without a recording has no summary or transcript. */
function offered(detail: MeetingDetail, part: ExportPart): boolean {
  switch (part) {
    case 'summary':
    case 'transcript':
      return detail.meeting.recorded
    case 'combined':
      return detail.comparison != null
    case 'other_notes':
      return (detail.other_notes ?? []).length > 0
    case 'notes':
      return true
  }
}

interface Props {
  detail: MeetingDetail
  anchor: RefObject<HTMLElement | null>
  trigger: RefObject<HTMLElement | null>
  onClose: () => void
  onCopied: () => void
}

/** Choose the parts, see how long the text is, then copy the service's "for an LLM" block. */
export function CopyForLlm({ detail, anchor, trigger, onClose, onCopied }: Props) {
  const meetingId = detail.meeting.id
  const comparisonId = detail.comparison?.id ?? null
  const drafts = useNoteDrafts()
  const combined = useCombinedDrafts()
  // Typed text goes to the service first, so the copy has it; without it nothing is copied.
  const [notes, setNotes] = useState<'saving' | 'saved' | { what: string; error: unknown }>('saving')
  useEffect(() => {
    let live = true
    void saveTypedText(drafts, combined, meetingId, comparisonId).then((unsaved) => {
      if (live) setNotes(unsaved ?? 'saved')
    })
    return () => {
      live = false
    }
  }, [drafts, combined, meetingId, comparisonId])
  const ready = notes === 'saved'
  const failed = typeof notes === 'object' ? notes : null

  const choices = {
    summary: useStoredFlag('copyForLlm.summary', true),
    combined: useStoredFlag('copyForLlm.combined', true),
    notes: useStoredFlag('copyForLlm.notes', true),
    // Off at first: the combined summary already holds what the others wrote.
    other_notes: useStoredFlag('copyForLlm.other_notes', false),
    transcript: useStoredFlag('copyForLlm.transcript', true),
  }
  const shown = PARTS.filter(({ part }) => offered(detail, part))
  const chosen = shown.filter(({ part }) => choices[part][0]).map(({ part }) => part)
  const text = useExportText(meetingId, 'llm', chosen, ready && chosen.length > 0)
  // While it recounts, the old count is not shown: it belongs to other parts or older text.
  const current = text.data && !text.isFetching ? text.data : undefined
  const [clipboardProblem, setProblem] = useState<string | null>(null)
  const problem = failed
    ? `${failed.what} not saved, so nothing can be copied: ${errorText(failed.error)}`
    : clipboardProblem

  const copy = () => {
    if (!current) return
    setProblem(null)
    navigator.clipboard.writeText(current.text).then(onCopied, () => setProblem('The clipboard could not be written.'))
  }

  const size =
    chosen.length === 0 ? 'Choose at least one part.'
    : failed ? 'Not counted'
    : text.isError ? `Could not be prepared: ${errorText(text.error)}`
    : current ? `${current.chars.toLocaleString('en-GB')} characters`
    : 'Counting…'
  const long = current && chosen.length > 0 && current.chars > LONG_COPY_CHARS

  return (
    <Popover label="Copy" anchor={anchor} trigger={trigger} align="end" onClose={onClose}>
      <div className={styles.box}>
        <p className={styles.title}>Copy</p>
        <div className={styles.parts}>
          {shown.map(({ part, label }) => {
            const [checked, setChecked] = choices[part]
            const empty = checked && current != null && !current.parts.includes(part)
            return (
              <Checkbox
                key={part}
                label={label}
                checked={checked}
                onChange={setChecked}
                hint={empty ? 'Nothing here yet' : undefined}
              />
            )
          })}
        </div>
        <p className={text.isError ? styles.problem : styles.size} aria-live="polite">
          <span className="num">{size}</span>
        </p>
        {long && (
          <p className={styles.long}>
            This is long. Some chat apps cut a paste this size or turn it into a file.
            {chosen.includes('transcript') && ' Leave out the transcript to make it shorter.'}
          </p>
        )}
        {problem && (
          <p className={styles.problem} role="alert">
            {problem}
          </p>
        )}
        <div className={styles.actions}>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              onClose()
              trigger.current?.focus()
            }}
          >
            Cancel
          </Button>
          <Button size="sm" variant="primary" disabled={!current || chosen.length === 0 || text.isError} onClick={copy}>
            Copy
          </Button>
        </div>
      </div>
    </Popover>
  )
}

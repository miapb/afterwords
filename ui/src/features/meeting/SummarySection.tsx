import { useEffect, useRef, useState, type MouseEvent, type Ref } from 'react'
import { errorText } from '../../api/errors'
import { useActionItems, useEngines, useSummaries, useSummary } from '../../api/queries'
import type { EngineStatus, MeetingDetail, Summary, SummaryVersion } from '../../api/types'
import { Button } from '../../components/Button'
import { MarkdownView } from '../../components/Markdown'
import { Menu } from '../../components/Menu'
import { ErrorState, Loading } from '../../components/States'
import { linesIn, withoutLines } from '../../lib/actionItems'
import { cx } from '../../lib/cx'
import { writerName } from '../../lib/engines'
import { formatDateTime } from '../../lib/format'
import { matchSpans, type Phrase } from '../../lib/search'
import type { MeetingState } from '../../lib/status'
import { OtherTypeNote } from '../meetingTypes/OtherTypeNote'
import bar from './MeetingTopBar.module.css'
import { SectionHead } from './SectionHead'
import head from './SectionHead.module.css'
import { SummaryCost } from './SummaryCost'
import { useSummaryDraft, useSummaryDrafts } from './summaryDraftsContext'
import styles from './SummarySection.module.css'
import { TriggerText } from './TriggerText'

function versionLabel(version: SummaryVersion, latest: boolean, engines: readonly EngineStatus[] | undefined): string {
  const when = formatDateTime(new Date(version.created_at))
  return `${when}, ${writerName(version, engines)}${latest ? ' (latest)' : ''}`
}

interface EditorProps {
  meetingId: number
  summary: Summary
  /** Not when it opens by itself, for a text that could not be saved before. */
  autoFocus: boolean
  onFocus: () => void
  /** The field was left. With byKey when Escape closed it, so focus can go back to the button that opened it. */
  onDone: (byKey: boolean) => void
}

/** The summary as Markdown, saved while typing, on leaving the field and on leaving the meeting. */
function SummaryEditor({ meetingId, summary, autoFocus, onFocus, onDone }: EditorProps) {
  const drafts = useSummaryDrafts()
  const draft = useSummaryDraft(meetingId)
  const problem = draft?.error ?? null
  const [text, setText] = useState(draft?.text ?? summary.body_markdown)
  // Escape leaves the field. Pressed while the text can't be saved, it also gives the text up, else the field would never close.
  const escape = useRef({ pressed: false, givesUp: false })

  // Only the version it was opened with: the ones it saves itself come back here too.
  const opened = useRef(summary)
  useEffect(() => {
    drafts.start(meetingId, opened.current)
    return () => void drafts.flush(meetingId)
  }, [drafts, meetingId])

  return (
    <div>
      <textarea
        className={head.editor}
        aria-label="Summary text"
        value={text}
        autoFocus={autoFocus}
        spellCheck
        onFocus={onFocus}
        onChange={(e) => {
          setText(e.target.value)
          drafts.edit(meetingId, e.target.value)
        }}
        onBlur={(e) => {
          const field = e.currentTarget
          const { pressed, givesUp } = escape.current
          escape.current = { pressed: false, givesUp: false }
          void drafts.saveNow(meetingId).then((saved) => {
            // Not when the person is back in the field.
            if (document.activeElement === field) return
            if (!saved && givesUp) drafts.discard(meetingId)
            onDone(pressed && (saved || givesUp))
          })
        }}
        onKeyDown={(e) => {
          if (e.key !== 'Escape') return
          escape.current = { pressed: true, givesUp: problem != null }
          e.currentTarget.blur()
        }}
      />
      {problem != null && (
        <p className={styles.problem} role="alert">
          {errorText(problem)} Your text is kept here; Escape gives it up.
        </p>
      )}
    </div>
  )
}

interface Props {
  detail: MeetingDetail
  state: MeetingState
  searchPhrases: readonly Phrase[]
  ref?: Ref<HTMLElement>
}

export function SummarySection({ detail, state, searchPhrases, ref }: Props) {
  const { meeting } = detail
  const versions = useSummaries(meeting.id, detail.summary != null)
  const engines = useEngines().data
  // null is the latest one, also when a newer one comes, as after an edit.
  const [versionId, setVersionId] = useState<number | null>(null)
  const latestId = detail.summary?.id ?? null
  const older = useSummary(meeting.id, versionId)
  const latest = versionId == null
  const shown = latest ? detail.summary : older.data
  const items = useActionItems({ meeting_id: meeting.id }, detail.summary != null)
  // The latest version's action items are listed with their ticks below, so its own section can go:
  // not before they are there, nor while a search hit is in it. An older version shows its own.
  const ranges = shown?.action_item_lines
  const itemsShown = items.isSuccess && !items.isPlaceholderData
  const hitInSection = searchPhrases.length > 0 && matchSpans(linesIn(shown?.body_markdown ?? '', ranges), searchPhrases).length > 0
  const hide = latest && itemsShown && !hitInSection
  const text = shown ? (hide ? withoutLines(shown.body_markdown, ranges) : shown.body_markdown) : ''
  const startsWithHeading = /^\s*#{1,6}\s/.test(text)
  const [opened, setOpened] = useState(false)
  // Text that could not be saved stays in the field until it is, also when the person comes back to the meeting.
  const editing = useSummaryDraft(meeting.id)?.error != null || opened
  const pencil = useRef<HTMLButtonElement>(null)
  const focusPencil = useRef(false)
  const endEdit = (byKey: boolean) => {
    focusPencil.current = byKey
    setOpened(false)
  }
  useEffect(() => {
    if (!editing && focusPencil.current) pencil.current?.focus()
    focusPencil.current = false
  }, [editing])
  const canEdit = latest && detail.summary != null && (state.kind === 'done' || state.kind === 'failed')
  // A click in the text edits it; a link, or marking text to copy, does not.
  const editOnClick = (e: MouseEvent) => {
    if (!canEdit || (e.target as Element).closest('a, button, summary')) return
    if (window.getSelection()?.toString()) return
    setOpened(true)
  }

  if (!detail.summary) {
    // A failure says so under the title; nothing more to add here.
    if (state.kind === 'failed') return null
    return (
      <section ref={ref} className={styles.section} aria-label="Summary">
        <p className={styles.waiting}>
          {state.kind === 'done' || state.kind === 'comparing'
            ? 'This meeting has no summary.'
            : state.kind === 'queued' && state.model
              ? 'The summary is written by itself when the model is downloaded. Settings, Engines shows how far it is.'
              : 'The summary appears here when processing is done.'}
        </p>
      </section>
    )
  }

  return (
    <section ref={ref} className={styles.section} aria-label="Summary">
      {canEdit && !editing && <OtherTypeNote meeting={meeting} />}
      <SectionHead title="Summary" quietTitle={startsWithHeading}>
        {shown && !editing && (
          <>
            <span>Written {formatDateTime(new Date(shown.created_at))}</span>
            {versions.data && versions.data.length > 1 && (
              <Menu
                label="Summary version"
                button={<TriggerText text={`${versions.data.length} versions`} />}
                buttonLabel="Summary version"
                buttonClassName={bar.ghost}
                align="end"
                items={versions.data.map((v, i) => ({
                  key: String(v.id),
                  label: versionLabel(v, i === 0, engines),
                  checked: v.id === (versionId ?? latestId),
                  onSelect: () => setVersionId(i === 0 ? null : v.id),
                }))}
              />
            )}
            <SummaryCost meetingId={meeting.id} summary={shown} />
            {canEdit && (
              <Button ref={pencil} size="sm" variant="ghost" icon="edit" onClick={() => setOpened(true)}>
                Edit the summary
              </Button>
            )}
          </>
        )}
      </SectionHead>
      {!latest && older.isPending && <Loading label="Loading the version" />}
      {!latest && older.isError && <ErrorState error={older.error} />}
      {editing ? (
        <SummaryEditor meetingId={meeting.id} summary={detail.summary} autoFocus={opened} onFocus={() => setOpened(true)} onDone={endEdit} />
      ) : (
        shown && (
          // The pencil above does the same for the keyboard.
          <div className={cx(head.lead, canEdit && styles.editable)} onClick={editOnClick}>
            <MarkdownView text={text} phrases={searchPhrases} language={meeting.text_language ?? null} />
          </div>
        )
      )}
    </section>
  )
}

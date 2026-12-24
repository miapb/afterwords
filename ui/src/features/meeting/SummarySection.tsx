import { useCallback, useEffect, useRef, useState, type MouseEvent, type Ref } from 'react'
import { errorText } from '../../api/errors'
import { useActionItems, useEditSummary, useEngines, useSummaries, useSummary } from '../../api/queries'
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
import styles from './SummarySection.module.css'
import { TriggerText } from './TriggerText'

function versionLabel(version: SummaryVersion, latest: boolean, engines: readonly EngineStatus[] | undefined): string {
  const when = formatDateTime(new Date(version.created_at))
  return `${when}, ${writerName(version, engines)}${latest ? ' (latest)' : ''}`
}

const SAVE_AFTER_MS = 1500

interface EditorProps {
  meetingId: number
  summary: Summary
  /** With byKey when Escape closed it, so focus can go back to the button that opened it. */
  onDone: (byKey: boolean) => void
}

/** The summary as Markdown, saved while typing, on leaving the field and on leaving the meeting. */
function SummaryEditor({ meetingId, summary, onDone }: EditorProps) {
  const { mutateAsync } = useEditSummary(meetingId)
  const [text, setText] = useState(summary.body_markdown)
  const [problem, setProblem] = useState<unknown>(null)
  // The version the next save builds on and what it holds; saves run one after another.
  const live = useRef({ id: summary.id, saved: summary.body_markdown, text: summary.body_markdown, chain: Promise.resolve() })

  const byKey = useRef(false)

  const flush = useCallback(() => {
    const s = live.current
    s.chain = s.chain.then(async () => {
      const now = s.text
      // An emptied field is not saved: the summary stays as it was.
      if (now === s.saved || !now.trim()) return
      try {
        const saved = await mutateAsync({ base_id: s.id, body_markdown: now })
        s.id = saved.id
        s.saved = now
        setProblem(null)
      } catch (error) {
        setProblem(error)
      }
    })
    return s.chain
  }, [mutateAsync])

  useEffect(() => {
    const timer = window.setTimeout(() => void flush(), SAVE_AFTER_MS)
    return () => window.clearTimeout(timer)
  }, [text, flush])
  useEffect(() => () => void flush(), [flush])

  return (
    <div>
      <textarea
        className={head.editor}
        aria-label="Summary text"
        value={text}
        autoFocus
        spellCheck
        onChange={(e) => {
          live.current.text = e.target.value
          setText(e.target.value)
        }}
        onBlur={(e) => {
          const field = e.currentTarget
          const key = byKey.current
          byKey.current = false
          void flush().then(() => {
            const s = live.current
            // Not when the person is back in the field, or the text could not be saved.
            if (document.activeElement !== field && (s.text === s.saved || !s.text.trim())) onDone(key)
          })
        }}
        onKeyDown={(e) => {
          if (e.key !== 'Escape') return
          // Text that cannot be saved is given up on Escape; else the field would never close.
          if (problem != null) onDone(true)
          else {
            byKey.current = true
            e.currentTarget.blur()
          }
        }}
      />
      {problem != null && (
        <p className={styles.problem} role="alert">
          {errorText(problem)} Your text is kept here.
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
  const [versionId, setVersionId] = useState<number | null>(null)
  const latestId = detail.summary?.id ?? null
  const older = useSummary(meeting.id, versionId != null && versionId !== latestId ? versionId : null)
  const latest = versionId == null || versionId === latestId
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
  const [editing, setEditing] = useState(false)
  const pencil = useRef<HTMLButtonElement>(null)
  const focusPencil = useRef(false)
  const endEdit = (byKey: boolean) => {
    focusPencil.current = byKey
    setEditing(false)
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
    setEditing(true)
  }

  if (!detail.summary) {
    // A failure says so under the title; nothing more to add here.
    if (state.kind === 'failed') return null
    return (
      <section ref={ref} className={styles.section} aria-label="Summary">
        <p className={styles.waiting}>
          {state.kind === 'done' || state.kind === 'comparing'
            ? 'This meeting has no summary.'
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
                  onSelect: () => setVersionId(v.id),
                }))}
              />
            )}
            <SummaryCost meetingId={meeting.id} summary={shown} />
            {canEdit && (
              <Button ref={pencil} size="sm" variant="ghost" icon="edit" onClick={() => setEditing(true)}>
                Edit the summary
              </Button>
            )}
          </>
        )}
      </SectionHead>
      {versionId != null && versionId !== latestId && older.isPending && <Loading label="Loading the version" />}
      {versionId != null && versionId !== latestId && older.isError && <ErrorState error={older.error} />}
      {editing ? (
        <SummaryEditor meetingId={meeting.id} summary={detail.summary} onDone={endEdit} />
      ) : (
        shown && (
          // The pencil above does the same for the keyboard.
          <div className={cx(head.lead, canEdit && styles.editable)} onClick={editOnClick}>
            <MarkdownView text={text} phrases={searchPhrases} />
          </div>
        )
      )}
    </section>
  )
}

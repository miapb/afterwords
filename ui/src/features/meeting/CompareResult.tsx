import { useEffect, useId, useRef, useState, type MouseEvent, type ReactNode, type Ref } from 'react'
import { errorText } from '../../api/errors'
import { useComparisons, useEngines } from '../../api/queries'
import type { Comparison, ComparisonVersion, EngineStatus, Job, MeetingDetail } from '../../api/types'
import { Button } from '../../components/Button'
import { MarkdownView } from '../../components/Markdown'
import { Menu } from '../../components/Menu'
import { ErrorState, Loading } from '../../components/States'
import { writerName } from '../../lib/engines'
import { choicesSupported } from '../../lib/compare'
import { cx } from '../../lib/cx'
import { formatDateTime } from '../../lib/format'
import { useSaveAnnouncement } from '../../lib/useSaveAnnouncement'
import { useSavedFlash } from '../../lib/useSavedFlash'
import { ApplyChoices } from './ApplyChoices'
import { combinedKey, useCombinedDraft, useCombinedDrafts } from './combinedDraftsContext'
import styles from './Compare.module.css'
import bar from './MeetingTopBar.module.css'
import { SectionHead } from './SectionHead'
import head from './SectionHead.module.css'
import { TriggerText } from './TriggerText'
import { OLDER_VERSION_HINT, type ShownComparison } from './useShownComparison'

const MAX_DRAFT_CHARS = 100_000

function versionLabel(version: ComparisonVersion, latest: boolean, engines: readonly EngineStatus[] | undefined): string {
  const when = formatDateTime(new Date(version.created_at))
  const how = version.updated_from != null ? ', with your choices' : ''
  return `${when}, ${writerName(version, engines)}${how}${version.edited ? ', edited' : ''}${latest ? ' (latest)' : ''}`
}

interface Props {
  detail: MeetingDetail & { comparison: Comparison }
  liveJob: Job | undefined
  version: ShownComparison
  /** A compare job is queued or running: an edit typed now could be saved after the run's last check. */
  paused: boolean
  ref?: Ref<HTMLElement>
}

/** The combined draft to edit and send on, and the update with the choices. */
export function CompareResult({ detail, liveJob, version, paused, ref }: Props) {
  const meetingId = detail.meeting.id
  const latest = detail.comparison
  const updating = paused && Boolean((liveJob ?? detail.meeting.job)?.applies_choices)
  const versions = useComparisons(meetingId, true)
  const engines = useEngines().data
  const { shown, older, olderQuery, pickedId, pick } = version

  return (
    <section ref={ref} className={styles.section} aria-label="Combined summary">
      {older && olderQuery.isPending && <Loading label="Loading the version" />}
      {older && olderQuery.isError && <ErrorState error={olderQuery.error} />}
      {shown && (
        <>
          <CombinedNotes
            meetingId={meetingId}
            language={detail.meeting.language}
            comparison={shown}
            older={older}
            paused={paused}
            updating={updating}
            meta={
              <>
                <span>Written {formatDateTime(new Date(shown.created_at))}</span>
                {versions.data && versions.data.length > 1 && (
                  <Menu
                    label="Combined summary version"
                    button={<TriggerText text={`${versions.data.length} versions`} />}
                    buttonLabel={`${String(versions.data.length)} versions of the combined summary`}
                    buttonClassName={bar.ghost}
                    align="end"
                    items={versions.data.map((v, i) => ({
                      key: String(v.id),
                      label: versionLabel(v, i === 0, engines),
                      checked: v.id === (pickedId ?? latest.id),
                      onSelect: () => pick(v.id),
                    }))}
                  />
                )}
              </>
            }
          />
          {!older && shown.disagreements.length > 0 && choicesSupported(shown) && (
            <div className={styles.found}>
              <ApplyChoices detail={detail} comparison={shown} liveJob={liveJob} above />
            </div>
          )}
        </>
      )}
    </section>
  )
}

interface CombinedProps {
  meetingId: number
  language: string | null
  comparison: Comparison
  older: boolean
  paused: boolean
  updating: boolean
  /** When it was written and its versions, beside the title. */
  meta: ReactNode
}

function CombinedNotes({ meetingId, language, comparison, older, paused, updating, meta }: CombinedProps) {
  const readOnly = older || paused
  const drafts = useCombinedDrafts()
  const key = combinedKey(meetingId, comparison.id)
  const draft = useCombinedDraft(key)
  const status = draft?.status ?? 'saved'
  const saved = useSavedFlash()
  const [previous, setPrevious] = useState(status)
  const announcement = useSaveAnnouncement(status, 'Combined summary')
  const headingId = useId()
  const noteId = useId()
  // Read as formatted text, like the summary; a click in it, or the pencil, shows the Markdown to edit.
  const [editing, setEditing] = useState(false)
  const editButton = useRef<HTMLButtonElement>(null)
  const focusPencil = useRef(false)
  useEffect(() => {
    if (!editing && focusPencil.current) editButton.current?.focus()
    focusPencil.current = false
  }, [editing])
  if (status !== previous) {
    setPrevious(status)
    if (status === 'saved') saved.show()
  }
  const text = draft?.text ?? comparison.body_markdown
  const edited = comparison.edited || (draft != null && draft.text !== comparison.generated_markdown)
  const tooLong = text.length > MAX_DRAFT_CHARS

  // Leaving the meeting saves at once, as for your notes.
  useEffect(() => () => void drafts.flush(key), [drafts, key])

  // A run that starts while the field is open would otherwise give it the focus back when it ends.
  if (readOnly && editing) setEditing(false)
  const startsWithHeading = /^\s*#{1,6}\s/.test(older ? comparison.body_markdown : text)
  const editOnClick = (e: MouseEvent) => {
    if (readOnly || (e.target as Element).closest('a, button, summary')) return
    if (window.getSelection()?.toString()) return
    setEditing(true)
  }

  return (
    <div>
      <SectionHead title="Combined summary" titleId={headingId} quietTitle={startsWithHeading}>
        {edited && <span>Edited</span>}
        {!readOnly && saved.visible && <span>Saved</span>}
        {!(editing && !readOnly) && meta}
        {!readOnly && !editing && (
          <Button ref={editButton} size="sm" variant="ghost" icon="edit" onClick={() => setEditing(true)}>
            Edit the combined summary
          </Button>
        )}
      </SectionHead>
      {editing && !readOnly ? (
        <textarea
          className={head.editor}
          aria-labelledby={headingId}
          value={text}
          autoFocus
          spellCheck
          onChange={(e) => drafts.edit(key, e.target.value)}
          onBlur={(e) => {
            void drafts.flush(key)
            // Still focused when the window lost focus: stay in the editor, as the summary does.
            if (document.activeElement !== e.currentTarget) setEditing(false)
          }}
          onKeyDown={(e) => {
            if (e.key !== 'Escape') return
            focusPencil.current = true
            e.currentTarget.blur()
          }}
        />
      ) : (
        // The pencil above does the same for the keyboard.
        <div
          role="group"
          lang={language ?? undefined}
          aria-labelledby={headingId}
          aria-describedby={readOnly ? noteId : undefined}
          className={cx(head.lead, readOnly ? styles.paused : styles.editable)}
          onClick={editOnClick}
        >
          <MarkdownView text={older ? comparison.body_markdown : text} />
        </div>
      )}
      {readOnly && (
        <p id={noteId} className={styles.muted}>
          {older
            ? `${OLDER_VERSION_HINT} Only the latest version can be edited and is exported.`
            : updating
              ? 'Editing is paused while the combined summary is updated with your choices.'
              : 'Editing is paused while the notes are compared.'}
        </p>
      )}
      {!older && status === 'failed' && (
        <p className={styles.error}>
          {tooLong
            ? `The combined summary can be at most ${MAX_DRAFT_CHARS.toLocaleString('en-GB')} characters, so it is not saved.`
            : `${errorText(draft?.error)} Your text is kept here and saving is tried again every few seconds.`}
        </p>
      )}
      <span className="visually-hidden" role="status">
        {announcement}
      </span>
    </div>
  )
}

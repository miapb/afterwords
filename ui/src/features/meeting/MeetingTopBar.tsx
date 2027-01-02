import { use, useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { errorText } from '../../api/errors'
import {
  exportText,
  useEngines,
  useExportFile,
  useExportFolders,
  useExportLogseq,
  useExportLogseqDb,
  useExportObsidian,
  useExportWord,
  useMeetingDecisions,
  useRedoSummary,
  useRetryMeeting,
  useSettings,
  useTranscript,
  useUpdateMeeting,
} from '../../api/queries'
import type { EngineName, EngineStatus, FilePart, Meeting, MeetingDetail } from '../../api/types'
import { ENGINES_SECTION_ID, OpenSettingsContext } from '../../app/openSettings'
import { Button } from '../../components/Button'
import { EngineSelect } from '../../components/EngineSelect'
import floating from '../../components/Floating.module.css'
import { Icon } from '../../components/Icon'
import { Menu, type MenuItem } from '../../components/Menu'
import { Popover } from '../../components/Popover'
import { cx } from '../../lib/cx'
import {
  cloudNotice,
  destinationName,
  findEngine,
  movedDestination,
  sentToText,
  sentToTitle,
  WHERE_UNCHECKED,
  whereTextAfterStop,
  whereTextCombined,
  whereTextGoes,
  whereUnchecked,
} from '../../lib/engines'
import { isProcessed, whyNotDeleted, type MeetingState } from '../../lib/status'
import { languageName } from '../../lib/format'
import { NOTICE_COPIED, useRecordingNotice } from '../../lib/recordingNotice'
import { jobSoundTo, soundTo, type SoundTo } from '../../lib/speechService'
import { markOthersTold } from '../../lib/toldOthers'
import { chooseSaveFolder } from '../../lib/saveFolder'
import { EXPORT_CONTENTS, exportParts, readExportContents, saveExportContents, type ExportContents } from '../../lib/exportContents'
import { FLASH_MS, useSavedFlash } from '../../lib/useSavedFlash'
import { SidebarButton } from '../sidebar/Sidebar'
import { CopyForLlm } from './CopyForLlm'
import { ExportForm, type ExportChoice } from './ExportForm'
import { TypeSelect } from '../meetingTypes/TypeSelect'
import { EngineMenu } from './EngineMenu'
import { LanguageDialog } from './MeetingLanguage'
import { combinedKey, saveTypedText, useCombinedDraft, useCombinedDrafts } from './combinedDraftsContext'
import { useNoteDraft, useNoteDrafts } from './noteDraftsContext'
import { PrintSheet } from './PrintSheet'
import styles from './MeetingTopBar.module.css'
import { ASK_TOGGLE_ID, NOTES_TOGGLE_ID, TRANSCRIPT_TOGGLE_ID } from './transcriptToggle'

interface Props {
  detail: MeetingDetail
  onError: (message: string | null) => void
  /** A moment of status text, set here or by the page, such as after Copy path. */
  flash: Flash | null
  onFlash: (flash: Flash | null) => void
  /** What opens beside or over the meeting, at the end of the bar. */
  children: ReactNode
}

export function MeetingTopBar({ detail, onError, flash, onFlash, children }: Props) {
  const { meeting } = detail
  const update = useUpdateMeeting(meeting.id)
  const engines = useEngines()
  const service = soundTo(useSettings().data)
  const sound = meeting.status === 'recording' ? service : jobSoundTo(meeting.job, service)
  const next = nextText(meeting, sound != null)
  const engine = next && findEngine(engines.data, next.engine)
  const sent = detail.sent_to ?? []
  // A recording is not summarized by itself with an engine that nobody has chosen yet.
  const waitsForChoice = engine?.needs_choice && meeting.recorded && !meeting.job?.engine
  const goes = next && engine && !engine.is_local && !waitsForChoice && !sent.some((s) => s.host === engine.host) ? next.words(engine) : null
  const went = sent.length > 0 ? { text: sentToText(sent), title: sentToTitle(sent) } : null
  // What is on its way comes first; what only may be sent never hides what has been. The title has both.
  const soundGoes = sound && nextSound(sound, meeting.status === 'recording', goes && engine ? engine : null)
  const shown = soundGoes ?? (next?.underWay ? (goes ?? went) : (went ?? goes))
  const cloud = shown && { text: shown.text, title: [soundGoes?.title, goes?.title, went?.title].filter(Boolean).join(' ') }
  const unchecked = !cloud && !engine && whereUnchecked(engines)
  const change = (patch: Parameters<typeof update.mutate>[0]) => {
    onError(null)
    update.mutate(patch, { onError: (e) => onError(`Not saved: ${errorText(e)}`) })
  }

  useEffect(() => {
    if (!flash) return
    const timer = window.setTimeout(() => onFlash(null), flash.path ? PATH_FLASH_MS : FLASH_MS)
    return () => window.clearTimeout(timer)
  }, [flash, onFlash])

  return (
    <header className={styles.bar}>
      <div className={styles.left}>
        <SidebarButton />
        {/* A recording's engine is chosen when its summary is redone; notes alone keep the menu for combining. */}
        {!meeting.recorded && <EngineMenu value={meeting.engine} onChange={(engine) => change({ engine })} label="Engine" />}
        {cloud && (
          <span className={styles.cloud} title={cloud.title}>
            <Icon name="cloud" size={15} />
            <span className={styles.cloudText}>{cloud.text}</span>
            {/* The names are nowhere else for somebody who cannot point at it. */}
            {sent.length > 1 && <span className="visually-hidden">{cloud.title}</span>}
          </span>
        )}
        {unchecked && (
          <span className={styles.cloud}>
            <span className={styles.cloudText}>{WHERE_UNCHECKED}</span>
          </span>
        )}
        <SaveStatus meetingId={meeting.id} flash={flash} />
      </div>
      {children}
    </header>
  )
}

interface Next {
  underWay: boolean
  engine: EngineName
  words: (to: EngineStatus) => { text: string; title: string }
}

/**
 * The engine that gets this meeting's text next, and how that is said; null when nothing is planned.
 * Under way: it goes by itself, or after Stop. Short in the bar; the whole sentence is its title.
 */
function nextText({ status, recorded, engine, job }: Meeting, withSound: boolean): Next | null {
  if (status === 'recording')
    return {
      underWay: true,
      engine,
      words: (to) => ({
        text: whereTextAfterStop(to),
        title: `${withSound ? '' : 'No sound is sent. '}After Stop, the transcript and your notes are sent to ${destinationName(to)} to write the summary.`,
      }),
    }
  if (job?.destination && (job.state === 'queued' || job.state === 'running'))
    return {
      underWay: true,
      engine: job.engine ?? engine,
      words: (to) => ({ text: whereTextGoes(to), title: `Text of this meeting goes to ${destinationName(to)}.${withSound ? '' : ' No sound is sent.'}` }),
    }
  if (!recorded)
    return {
      underWay: false,
      engine,
      words: (to) => ({
        text: whereTextCombined(to),
        title: `Your notes and the notes from others are sent to ${destinationName(to)} when you combine them.`,
      }),
    }
  return null
}

/** The sound goes first, to become text; the text may then go to `engine`. */
function nextSound(to: SoundTo, recording: boolean, engine: EngineStatus | null): { text: string; title: string } {
  const text = engine ? `, text to ${engine.host ?? destinationName(engine)}` : ''
  return recording
    ? {
        text: `After Stop, sound goes to ${to.name}${text}`,
        title: `After Stop, the parts of the recording with speech are sent to ${to.name} (${to.host}) to become text.`,
      }
    : {
        text: `Sound goes to ${to.name}${text}`,
        title: `The parts of the recording with speech are sent to ${to.name} (${to.host}) to become text.`,
      }
}

interface ActionsProps {
  detail: MeetingDetail
  state: MeetingState
  drawerOpen: boolean
  onToggleDrawer: () => void
  /** Whether your notes show beside the part; null when there is nothing to show them beside. */
  notesBeside: boolean | null
  onToggleNotes: () => void
  /** Whether the ask view is open; null when it cannot be opened, as while recording. */
  askOpen: boolean | null
  onToggleAsk: () => void
  /** Opens the form for notes someone else took; null when they have a tab of their own already. */
  onAddOthersNotes: (() => void) | null
  /** A question is being answered, so the meeting cannot be deleted yet. */
  answering: boolean
  onDelete: () => void
  onError: (message: string | null) => void
  onFlash: (flash: Flash) => void
}

/** What opens beside or over the meeting, at the end of its top bar. */
export function MeetingActions({ detail, state, drawerOpen, onToggleDrawer, notesBeside, onToggleNotes, askOpen, onToggleAsk, onAddOthersNotes, answering, onDelete, onError, onFlash }: ActionsProps) {
  const { meeting } = detail
  return (
    <div className={styles.right}>
      {notesBeside != null && (
        <button
          id={NOTES_TOGGLE_ID}
          type="button"
          className={cx(styles.transcript, notesBeside && styles.transcriptOn, 'press')}
          aria-pressed={notesBeside}
          title="Notes"
          onClick={onToggleNotes}
        >
          <Icon name="notes" size={16} />
          <span className={styles.transcriptText}>Notes</span>
        </button>
      )}
      {askOpen != null && (
        <button
          id={ASK_TOGGLE_ID}
          type="button"
          className={cx(styles.transcript, askOpen && styles.transcriptOn, 'press')}
          aria-pressed={askOpen}
          title="Ask"
          onClick={onToggleAsk}
        >
          <Icon name="ask" size={16} />
          <span className={styles.transcriptText}>Ask</span>
        </button>
      )}
      {meeting.recorded && (
        <button
          id={TRANSCRIPT_TOGGLE_ID}
          type="button"
          className={cx(styles.transcript, drawerOpen && styles.transcriptOn, 'press')}
          aria-pressed={drawerOpen}
          title="Transcript"
          onClick={onToggleDrawer}
        >
          <Icon name="transcript" size={16} />
          <span className={styles.transcriptText}>Transcript</span>
        </button>
      )}
      <MoreMenu detail={detail} state={state} onAddOthersNotes={onAddOthersNotes} answering={answering} onDelete={onDelete} onError={onError} onFlash={onFlash} />
    </div>
  )
}

/** A moment of status text; a file path stays longer, so it can be read. */
export interface Flash {
  text: string
  /** Shown after the text, cut at its start when the bar is short, so the file name stays. */
  path?: string
}

const PATH_FLASH_MS = 8000

/** "Saved" for a moment after the notes are stored; a failure stays until the next save works. */
function SaveStatus({ meetingId, flash }: { meetingId: number; flash: Flash | null }) {
  const drafts = useNoteDrafts()
  const draft = useNoteDraft(meetingId)
  const status = draft?.status ?? 'saved'
  const [previous, setPrevious] = useState(status)
  const saved = useSavedFlash()
  if (status !== previous) {
    setPrevious(status)
    if (status === 'saved') saved.show()
  }

  if (status === 'failed') {
    return (
      <span className={styles.saved} data-long>
        Not saved
        <Button size="sm" variant="accent" onClick={() => void drafts.flush(meetingId)}>
          Try again
        </Button>
      </span>
    )
  }
  if (flash?.path) {
    return (
      <span className={cx(styles.saved, styles.savedPath)} data-long title={`${flash.text} ${flash.path}`}>
        {flash.text}
        <span className={styles.savedPathText}>
          <bdi>{flash.path}</bdi>
        </span>
      </span>
    )
  }
  const text = flash?.text ?? (saved.visible ? 'Saved' : null)
  return text ? <span className={styles.saved} data-long={flash ? true : undefined}>{text}</span> : null
}

function MoreMenu({
  detail,
  state,
  onAddOthersNotes,
  answering,
  onDelete,
  onError,
  onFlash,
}: {
  detail: MeetingDetail
  state: MeetingState
  onAddOthersNotes: (() => void) | null
  answering: boolean
  onDelete: () => void
  onError: (message: string | null) => void
  onFlash: (flash: Flash) => void
}) {
  const { copy: copyNotice } = useRecordingNotice()
  const { meeting } = detail
  const [open, setOpen] = useState<'delete' | 'copy' | 'redo' | 'language' | 'export' | null>(null)
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const drafts = useNoteDrafts()
  const combined = useCombinedDrafts()
  const redo = useRedoSummary(meeting.id)
  const retry = useRetryMeeting(meeting.id)
  const update = useUpdateMeeting(meeting.id)
  const exportFile = useExportFile(meeting.id)
  const exportLogseq = useExportLogseq(meeting.id)
  const exportLogseqDb = useExportLogseqDb(meeting.id)
  const exportWord = useExportWord(meeting.id)
  const exportObsidian = useExportObsidian(meeting.id)
  // A new id per print: a sheet left over when afterprint never came still prints again.
  const [printing, setPrinting] = useState<{ id: number; text: string } | null>(null)
  const printed = useCallback(() => setPrinting(null), [])
  const [contents, setContents] = useState(readExportContents)
  const folders = useExportFolders()
  const engines = useEngines().data
  const logseqProblem = folders.data && !folders.data.logseq_ready ? (folders.data.logseq_problem ?? '') : null

  const language = meeting.recorded && meeting.language ? languageName(meeting.language) : null
  const comparing = state.kind === 'comparing'
  const blocked = whyNotDeleted(state, answering)
  const busy = state.kind === 'processing' || state.kind === 'queued' || state.kind === 'recording' || comparing
  // The service's own rule for exports, so the menu and the answer agree.
  const unfinished =
    meeting.status === 'recording' ? 'Still recording'
    : comparing ? 'Wait until the comparison is done'
    : meeting.status === 'queued' || meeting.status === 'processing' ? 'Still being processed'
    : null
  const draft = useNoteDraft(meeting.id)
  const comparisonId = detail.comparison?.id ?? null
  const combinedDraft = useCombinedDraft(combinedKey(meeting.id, comparisonId ?? -1))
  const cachedTranscript = useTranscript(meeting.id, false).data
  const noTranscript =
    !meeting.recorded ||
    (cachedTranscript ? cachedTranscript.segments.length === 0 : meeting.status === 'recording' || meeting.status === 'queued')
  const nothingToCopy =
    !detail.summary &&
    !(draft?.text ?? detail.note).trim() &&
    !(detail.other_notes ?? []).some((n) => n.body_markdown.trim()) &&
    !(combinedDraft?.text ?? detail.comparison?.body_markdown ?? '').trim() &&
    noTranscript

  // Typed text goes to the service first: it renders what it has stored. Nothing is exported
  // without it.
  const saveNotes = async () => {
    const unsaved = await saveTypedText(drafts, combined, meeting.id, comparisonId)
    if (unsaved) onError(`${unsaved.what} not saved, so nothing was exported: ${errorText(unsaved.error)}`)
    return unsaved == null
  }
  const failed = (e: unknown) => onError(`Export failed: ${errorText(e)}`)
  const hasCombined = Boolean((combinedDraft?.text ?? detail.comparison?.body_markdown ?? '').trim())
  const hasSummary = Boolean(detail.summary?.body_markdown.trim())
  const partsFor = (chosen: ExportContents) => exportParts(chosen, { summary: hasSummary, combined: hasCombined })

  const saveAs = (to: typeof exportFile) => (parts: FilePart[]) => {
    onError(null)
    void saveNotes().then(async (saved) => {
      if (!saved) return
      const folder = await chooseSaveFolder(folders.data?.export_dir)
      if (folder === null) return
      to.mutate(
        { parts, folder },
        { onSuccess: (result) => onFlash({ text: 'Saved to', path: result.path }), onError: failed },
      )
    })
  }
  const saveFile = saveAs(exportFile)
  const saveWord = saveAs(exportWord)
  const sendToObsidian = (parts: FilePart[]) => {
    onError(null)
    void saveNotes().then((saved) => {
      if (!saved) return
      exportObsidian.mutate(parts, {
        onSuccess: (result) =>
          onFlash({ text: result.replaced ? 'Updated in Obsidian:' : 'Sent to Obsidian:', path: result.path }),
        onError: failed,
      })
    })
  }

  const print = (parts: FilePart[]) => {
    onError(null)
    void saveNotes().then((saved) => {
      if (!saved) return
      exportText(meeting.id, 'markdown', parts).then(
        (result) => setPrinting((now) => ({ id: (now?.id ?? 0) + 1, text: result.text })),
        (e: unknown) => onError(`Not printed: ${errorText(e)}`),
      )
    })
  }

  const sendToLogseq = () => {
    onError(null)
    void saveNotes().then((saved) => {
      if (!saved) return
      exportLogseq.mutate(null, {
        onSuccess: (result) =>
          onFlash({ text: `${result.replaced ? 'Updated in' : 'Sent to'} Logseq:`, path: result.page }),
        onError: failed,
      })
    })
  }

  const dbGraph = folders.data?.logseq_db_graph ?? ''
  const sendToLogseqDb = () => {
    onError(null)
    void saveNotes().then((saved) => {
      if (!saved) return
      exportLogseqDb.mutate(null, {
        onSuccess: (result) => {
          onFlash({ text: `${result.action === 'create' ? 'Sent to' : 'Updated in'} Logseq graph "${result.graph}":`, path: result.page })
          if (result.warning) onError(result.warning)
        },
        onError: failed,
      })
    })
  }

  const logseqBlocked = unfinished ?? logseqProblem?.replace(/\.$/, '')
  const obsidianBlocked = unfinished ?? folders.data?.obsidian_problem?.replace(/\.$/, '')
  const targets: (ExportChoice<string> & { run: (parts: FilePart[]) => void })[] = [
    { value: 'file', label: 'Markdown file', run: saveFile },
    { value: 'word', label: 'Word file', run: saveWord },
    { value: 'print', label: 'Print or PDF', run: print },
    ...(folders.data?.obsidian_vault_dir
      ? [{ value: 'obsidian', label: 'Obsidian', disabled: obsidianBlocked != null, hint: obsidianBlocked, run: sendToObsidian }]
      : []),
    // With a database graph chosen and no graph folder set, the folder export only adds a dead row.
    ...(dbGraph && folders.data?.logseq_graph_dir === ''
      ? []
      : [{ value: 'logseq', label: 'Logseq', disabled: logseqBlocked != null, hint: logseqBlocked, run: sendToLogseq }]),
    ...(dbGraph ? [{ value: 'logseq-db', label: `Logseq graph "${dbGraph}"`, run: sendToLogseqDb }] : []),
  ]
  const items: MenuItem[] = [
    {
      key: 'copy-llm',
      label: 'Copy',
      disabled: nothingToCopy,
      hint: nothingToCopy ? 'Nothing to copy yet' : undefined,
      onSelect: () => setOpen('copy'),
    },
    {
      key: 'export',
      label: 'Export',
      disabled: unfinished != null,
      hint: unfinished ?? undefined,
      onSelect: () => setOpen('export'),
    },
  ]
  if (meeting.recorded) {
    items.push({
      key: 'notice',
      label: 'Copy recording notice',
      hint: 'A sentence to tell the others',
      onSelect: () => {
        copyNotice().then(
          () => {
            onFlash({ text: NOTICE_COPIED })
            if (state.kind === 'recording') markOthersTold(meeting.id)
          },
          () => onError('Not copied: the clipboard could not be written.'),
        )
      },
    })
  }
  // A meeting without a recording has no transcript, so no summary to retry or redo.
  if (meeting.recorded && state.kind === 'failed' && state.summary) {
    const moved = state.redo ? null : movedDestination(meeting.job?.destination, findEngine(engines, state.engine))
    items.push({
      key: 'retry',
      label: 'Retry summary',
      hint: moved ? (moved.is_local ? 'Now runs on this PC' : `Now sent to ${destinationName(moved)}`) : undefined,
      onSelect: () => {
        onError(null)
        const after = { onError: (e: unknown) => onError(errorText(e)) }
        if (state.redo) redo.mutate({ engine: state.engine }, after)
        else retry.mutate(undefined, after)
      },
    })
  } else if (meeting.recorded && meeting.status === 'done' && detail.summary) {
    items.push({
      key: 'redo',
      label: 'Redo summary',
      disabled: busy,
      onSelect: () => setOpen('redo'),
    })
  }
  if (onAddOthersNotes) {
    items.push({
      key: 'others',
      label: 'Add someone’s notes',
      hint: 'To compare them with yours',
      onSelect: onAddOthersNotes,
    })
  }
  if (language && isProcessed(state)) {
    items.push({ key: 'language', label: 'Change language', onSelect: () => setOpen('language') })
  }
  // An older service has neither field: no archive or keep then.
  if ('archived' in meeting && 'keep' in meeting) {
    const change = (patch: { archived?: boolean; keep?: boolean }, done: string) => {
      onError(null)
      update.mutate(patch, { onSuccess: () => onFlash({ text: done }), onError: (e) => onError(errorText(e)) })
    }
    // Protecting a meeting is no longer offered; one protected earlier can still be released.
    const keepItem: MenuItem | null = meeting.keep
      ? {
          key: 'keep',
          label: 'Allow archiving and deleting',
          hint: 'The rules for old meetings apply again',
          onSelect: () => change({ keep: false }, 'No longer protected'),
        }
      : null
    items.push(
      meeting.archived
        ? {
            key: 'archive',
            label: 'Unarchive',
            onSelect: () => change({ archived: false }, 'Unarchived'),
          }
        : {
            key: 'archive',
            label: 'Archive',
            onSelect: () => change({ archived: true }, 'Archived'),
          },
    )
    if (keepItem) items.push(keepItem)
  }
  items.push({
    key: 'delete',
    label: 'Delete',
    danger: true,
    disabled: blocked != null,
    hint: blocked ?? undefined,
    onSelect: () => setOpen('delete'),
  })

  return (
    <div className={floating.anchor} ref={anchor}>
      <Menu
        label="More actions"
        button={<Icon name="more" size={18} />}
        buttonLabel="More actions"
        buttonClassName={styles.iconButton}
        align="end"
        items={inGroups(items)}
        triggerRef={trigger}
        onOpen={() => setOpen(null)}
      />
      {printing && <PrintSheet key={printing.id} text={printing.text} onDone={printed} />}
      {open === 'copy' && (
        <CopyForLlm
          detail={detail}
          anchor={anchor}
          trigger={trigger}
          onClose={() => setOpen(null)}
          onCopied={() => {
            setOpen(null)
            onFlash({ text: 'Copied' })
            trigger.current?.focus()
          }}
        />
      )}
      {open === 'export' && (
        <Popover label="Export" anchor={anchor} trigger={trigger} align="end" onClose={() => setOpen(null)}>
          <ExportForm
            contents={contents}
            contentChoices={EXPORT_CONTENTS.map(({ value, label }) => {
              const missing = value === 'combined' ? !hasCombined : !hasSummary
              return { value, label, disabled: missing, hint: missing ? (value === 'combined' ? 'No combined summary yet' : 'No summary yet') : undefined }
            })}
            targets={targets}
            onCancel={() => {
              setOpen(null)
              trigger.current?.focus()
            }}
            onExport={(chosen, target) => {
              setOpen(null)
              trigger.current?.focus()
              setContents(chosen)
              saveExportContents(chosen)
              targets.find((t) => t.value === target)?.run(partsFor(chosen))
            }}
          />
        </Popover>
      )}
      {open === 'redo' && (
        <Popover label="Redo the summary" anchor={anchor} trigger={trigger} align="end" onClose={() => setOpen(null)}>
          <RedoForm
            current={meeting.engine}
            currentType={meeting.type_id ?? null}
            onCancel={() => {
              setOpen(null)
              trigger.current?.focus()
            }}
            onRedo={(engine, typeId) => {
              setOpen(null)
              trigger.current?.focus()
              onError(null)
              redo.mutate({ engine, type_id: typeId ?? undefined }, {
                // The meeting keeps the engine last used, so a later redo or comparison starts from it.
                onSuccess: () => {
                  if (engine !== meeting.engine) update.mutate({ engine }, { onError: (e) => onError(`Not saved: ${errorText(e)}`) })
                },
                onError: (e) => onError(errorText(e)),
              })
            }}
          />
        </Popover>
      )}
      {language && (
        <LanguageDialog
          meeting={meeting}
          name={language}
          open={open === 'language'}
          onClose={() => {
            setOpen(null)
            trigger.current?.focus()
          }}
        />
      )}
      {open === 'delete' && (
        <Popover label="Delete this meeting?" anchor={anchor} trigger={trigger} align="end" onClose={() => setOpen(null)}>
          <div className={styles.confirm}>
            <p className={styles.confirmTitle}>Delete “{meeting.title}”?</p>
            <WhatStays meetingId={meeting.id} />
            <div className={styles.confirmActions}>
              <Button size="sm" variant="ghost" data-autofocus onClick={() => {
                setOpen(null)
                trigger.current?.focus()
              }}>
                Cancel
              </Button>
              <Button
                size="sm"
                variant="danger"
                onClick={() => {
                  setOpen(null)
                  void drafts.flush(meeting.id)
                  if (comparisonId != null) void combined.flush(combinedKey(meeting.id, comparisonId))
                  onDelete()
                }}
              >
                Delete
              </Button>
            </div>
          </div>
        </Popover>
      )}
    </div>
  )
}

const GROUPS: { label: string; keys: string[] }[] = [
  { label: 'Share', keys: ['copy-llm', 'export', 'notice'] },
  { label: 'Change', keys: ['others', 'language', 'retry', 'redo'] },
  { label: 'Put away', keys: ['keep', 'archive', 'delete'] },
]

function inGroups(items: readonly MenuItem[]): MenuItem[] {
  const placed = GROUPS.flatMap(({ label, keys }) =>
    keys.flatMap((key) => items.filter((item) => item.key === key).map((item) => ({ ...item, group: label }))),
  )
  return [...placed, ...items.filter((item) => !GROUPS.some(({ keys }) => keys.includes(item.key)))]
}

interface RedoFormProps {
  current: EngineName
  currentType: number | null
  onCancel: () => void
  /** The type is null when it was left as it is. */
  onRedo: (engine: EngineName, typeId: number | null) => void
}

function RedoForm({ current, currentType, onCancel, onRedo }: RedoFormProps) {
  const engines = useEngines()
  const [engine, setEngine] = useState(current)
  const [typeId, setTypeId] = useState(currentType)
  const status = findEngine(engines.data, engine)
  const unusable = status != null && !status.usable
  const openSettings = use(OpenSettingsContext)
  return (
    <form
      className={styles.confirm}
      onSubmit={(event) => {
        event.preventDefault()
        if (!unusable) onRedo(engine, typeId === currentType ? null : typeId)
      }}
    >
      <p className={styles.confirmTitle}>Redo the summary</p>
      <TypeSelect value={typeId} onChange={setTypeId} ariaLabel="Meeting type" />
      <EngineSelect value={engine} onChange={setEngine} ariaLabel="Engine" />
      <p className={styles.confirmText}>
        {unusable
          ? (status.reason ?? 'This engine is not ready.')
          : status
            ? (cloudNotice(status) ?? 'Nothing leaves this PC.')
            : WHERE_UNCHECKED}
      </p>
      <div className={styles.confirmActions}>
        {unusable && (
          <Button size="sm" variant="ghost" onClick={() => openSettings(ENGINES_SECTION_ID)}>
            Set up in Settings
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button size="sm" variant="primary" type="submit" disabled={unusable} data-autofocus={unusable ? undefined : true}>
          Redo
        </Button>
      </div>
    </form>
  )
}

/** What a delete does not reach. The decisions of the meeting stay in the log of a series, also one it has left. */
function WhatStays({ meetingId }: { meetingId: number }) {
  const recorded = useMeetingDecisions(meetingId).data?.recorded
  const count = new Set(recorded?.map((version) => version.decision_id)).size
  const kept = !recorded
    ? 'Exports, backups and logged decisions are kept.'
    : count === 0
      ? 'Exports and backups are kept.'
      : `Exports, backups and its ${count === 1 ? 'logged decision' : `${count} logged decisions`} are kept.`
  return <p className={styles.confirmText}>{kept}</p>
}

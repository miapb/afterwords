import { use, useEffect, useId, useRef, useState } from 'react'
import { ApiError, errorText } from '../../api/errors'
import { useActionItems, useEngines, useMeeting, useMeetingDecisions, useRedoSummary, useRetryMeeting, useSeries, useSettings, useSetup, useStopTranscription, useUpdateMeeting } from '../../api/queries'
import type { EngineName, Job, MeetingDetail, MeetingsQuery, RecordAs, RecordingStatus } from '../../api/types'
import { OpenSettingsContext } from '../../app/openSettings'
import { Button } from '../../components/Button'
import { ErrorState, Loading } from '../../components/States'
import { Tabs, type TabItem } from '../../components/Tabs'
import { ProgressBar } from '../../components/ProgressBar'
import { openCount } from '../../lib/actionItems'
import { cx } from '../../lib/cx'
import { findEngine, movedDestination, retryLabel } from '../../lib/engines'
import { openChoices, otherNoteId } from '../../lib/compare'
import { formatLength, languageName } from '../../lib/format'
import { NOTICE_COPIED } from '../../lib/recordingNotice'
import type { HitFocus, HitTab, Phrase } from '../../lib/search'
import { sleptText } from '../../lib/sleeps'
import { speechModelBytes } from '../../lib/speechModel'
import { soundTo } from '../../lib/speechService'
import { failureText, isAnswering, isProcessed, meetingState, recordedTracks, workingText, type MeetingState } from '../../lib/status'
import { useFocusAfter } from '../../lib/useFocusAfter'
import { ActionItemsBlock } from '../actionItems/ActionItemsBlock'
import { DecisionsBlock } from '../decisions/DecisionsBlock'
import { StandupBlock } from '../standups/StandupBlock'
import { FirstHome, type SetupNote } from '../home/FirstHome'
import { HomePage } from '../home/HomePage'
import { SinceLastTime } from '../series/SinceLastTime'
import { SidebarButton } from '../sidebar/Sidebar'
import { TellOthers } from '../recording/TellOthers'
import { EngineMenu } from './EngineMenu'
import { CompareResult } from './CompareResult'
import { ComparisonView } from './ComparisonView'
import { MeetingActions, MeetingTopBar, type Flash } from './MeetingTopBar'
import { MeetingDetails } from './MeetingDetails'
import { MeetingLanguage } from './MeetingLanguage'
import { NotesSection } from './NotesSection'
import { OtherNotesSection } from './OtherNotesSection'
import { useNoteDrafts } from './noteDraftsContext'
import styles from './MeetingPane.module.css'
import { StartTimeEditor } from './StartTimeEditor'
import { SummarySection } from './SummarySection'
import { TitleEditor } from './TitleEditor'
import { COMPARISON_TOGGLE_ID, MEETING_STATE_ID } from './transcriptToggle'
import { useShownComparison } from './useShownComparison'
import { useTimeLeft } from './useTimeLeft'
import { useWorkAnnouncement } from './useWorkAnnouncement'

type View = 'comparison' | 'ask'
/** The parts of a meeting that each have a tab; the comparison's tab opens its view. */
type Part = 'summary' | 'actions' | 'notes' | 'others' | 'decisions' | 'standup'
// Where a search hit lands. The combined summary sits under the notes from others.
const HIT_PARTS: Partial<Record<HitTab, Part>> = { summary: 'summary', others: 'others', combined: 'others', decisions: 'decisions' }

interface Props {
  meetingId: number | null
  /** Set when a search hit opened the meeting, or the comparison or ask view is open: the part to show, and the transcript line to mark. */
  focus: HitFocus | null
  /** The search's words, to mark in the notes' neighbours; empty when not searching. */
  searchPhrases: readonly Phrase[]
  liveJob: Job | undefined
  /** All queued and running jobs, questions included, from the polled state. */
  queue: readonly Job[] | undefined
  recording: RecordingStatus | undefined
  /** What the meeting list shows, for the front page. */
  listQuery: MeetingsQuery
  /** No meetings at all yet. */
  firstRun: boolean
  /** How the first-run setup ended in this run, for the first home page. */
  setupNote: SetupNote
  /** The setup screen just closed, so the first home page takes focus once. */
  setupFocus: boolean
  onSetupFocused: () => void
  /** Starts a recording from the home page; null while one cannot start. */
  onRecord: ((how?: RecordAs) => void) | null
  onImport: () => void
  /** A short message for the empty page, such as why the meeting closed. */
  notice: string | null
  /** Leaves the meeting, with the message to show. */
  onGone: (message: string) => void
  onDelete: (meetingId: number, title: string) => void
  drawerOpen: boolean
  onToggleDrawer: () => void
  notesOpen: boolean
  onToggleNotes: () => void
  /** Counts up each time the notes panel asks for the form for someone else's notes. */
  addOthersAsked: number
  /** Opens the transcript drawer at a line, from the comparison or ask view. */
  onOpenLine: (view: View, segmentId: number) => void
  /** Switches between the notes page (null) and the comparison or ask view. */
  onShowView: (view: View | null) => void
}

export function MeetingPane(props: Props) {
  const { meetingId, firstRun, notice, onGone } = props
  const detail = useMeeting(meetingId)
  const drafts = useNoteDrafts()
  const gone = detail.error instanceof ApiError && detail.error.status === 404

  useEffect(() => {
    if (!gone || meetingId == null) return
    drafts.discard(meetingId)
    onGone('That meeting is no longer there. It was deleted, maybe from another window.')
  }, [gone, meetingId, drafts, onGone])

  if (meetingId == null) {
    return (
      <>
        <header className={styles.bar}>
          <SidebarButton />
        </header>
        <div className={styles.scroll}>
          <div className={notice ? styles.reading : undefined}>
            {notice ? (
              <Notice text={notice} />
            ) : firstRun ? (
              <FirstHome
                setupNote={props.setupNote}
                takeFocus={props.setupFocus}
                onFocused={props.onSetupFocused}
                onRecord={props.onRecord && (() => props.onRecord?.())} onImport={props.onImport} />
            ) : (
              <HomePage query={props.listQuery} recording={props.recording} onRecord={props.onRecord} />
            )}
          </div>
        </div>
      </>
    )
  }

  if (!detail.data) {
    return (
      <>
        <header className={styles.bar}>
          <SidebarButton />
        </header>
        <div className={styles.scroll}>
          <div className={styles.reading}>
            {detail.isPending && <Loading label="Loading the meeting" />}
            {detail.isError && !gone && (
              <ErrorState title="This meeting could not be loaded" error={detail.error} onRetry={() => void detail.refetch()} />
            )}
          </div>
        </div>
      </>
    )
  }

  return (
    <MeetingView
      // Opening another hit starts the view again at that hit; a transcript line opens in the drawer,
      // so the page stays where it is, and the comparison view keeps the version picked on the notes page.
      key={props.focus && !['transcript', 'comparison', 'ask'].includes(props.focus.tab) ? `${meetingId}:${props.focus.tab}:${props.focus.line ?? ''}` : meetingId}
      detail={detail.data}
      {...props}
    />
  )
}

/** Gets focus, so after the meeting closes the keyboard is not left on a button that is gone. */
function Notice({ text }: { text: string }) {
  const ref = useRef<HTMLParagraphElement>(null)
  useEffect(() => ref.current?.focus(), [])
  return (
    <p ref={ref} className={styles.emptyLine} tabIndex={-1} role="status">
      {text}
    </p>
  )
}

function MeetingView({
  detail,
  focus,
  searchPhrases,
  liveJob,
  queue,
  recording,
  onDelete,
  drawerOpen,
  onToggleDrawer,
  onOpenLine,
  onShowView,
  notesOpen,
  onToggleNotes,
  addOthersAsked,
}: Props & { detail: MeetingDetail }) {
  const { meeting } = detail
  const state = meetingState(meeting, liveJob, speechModelBytes(useSetup().data))
  const announcement = useWorkAnnouncement(detail, state, liveJob)
  // An older service does not say.
  const canStop = (state.kind === 'processing' || state.kind === 'queued') && ((liveJob ?? meeting.job)?.can_stop ?? false)
  const left = useTimeLeft(liveJob)
  const liveRecording = recording?.active && recording.meeting_id === meeting.id ? recording : undefined
  const rename = useUpdateMeeting(meeting.id)
  const update = useUpdateMeeting(meeting.id)
  const [actionError, setActionError] = useState<string | null>(null)
  const [flash, setFlash] = useState<Flash | null>(null)
  const notesRef = useRef<HTMLElement>(null)
  const summaryRef = useRef<HTMLElement>(null)
  const othersRef = useRef<HTMLElement>(null)
  const combinedRef = useRef<HTMLElement>(null)
  const pageRef = useRef<HTMLElement>(null)
  const comparisonHeading = useRef<HTMLHeadingElement>(null)
  const version = useShownComparison(meeting.id, detail.comparison ?? null)
  const comparisonOpen = focus?.tab === 'comparison' && detail.comparison != null && state.kind !== 'recording'
  // Ask is a panel beside the page, so the page keeps its tab.
  const askOpen = focus?.tab === 'ask' && focus.line == null && state.kind !== 'recording'
  const view = comparisonOpen ? 'comparison' : null
  // The meeting cannot be deleted while a question about it is being answered.
  const answering = isAnswering(queue, meeting.id)
  const waitsForOther = queue?.some((j) => j.meeting_id !== meeting.id && j.state === 'running') ?? false
  const language = meeting.language ? languageName(meeting.language) : null
  const second = meeting.second_language ? languageName(meeting.second_language) : null
  const sleeps = detail.sleeps ?? []
  const busy = state.kind === 'recording' || state.kind === 'processing' || state.kind === 'queued'
  const [picked, setPicked] = useState<Part>(() => (focus && HIT_PARTS[focus.tab]) ?? (meeting.recorded ? 'summary' : 'actions'))
  // Hard to guess what it is for before there are notes from others, so its tab waits for them. Once opened
  // it stays, so what is typed in its form is never out of reach.
  const [othersOpened, setOthersOpened] = useState(picked === 'others')
  const [addingOthers, setAddingOthers] = useState(0)
  const othersTab = !meeting.recorded || othersOpened || detail.comparison != null || (detail.other_notes ?? []).length > 0
  const settings = useSettings().data
  const [askedBefore, setAskedBefore] = useState(addOthersAsked)
  if (askedBefore !== addOthersAsked) {
    setAskedBefore(addOthersAsked)
    setPicked('others')
    setOthersOpened(true)
    setAddingOthers(addingOthers + 1)
  }
  const standupSeries = useSeries().data?.some((s) => s.id === meeting.series_id && s.kind === 'standup') ?? false
  const part: Part =
    picked === 'summary' && !meeting.recorded
      ? 'actions'
      : picked === 'standup' && !standupSeries
        ? 'decisions'
        : picked
  const panelId = useId()
  const tabId = (key: Part | 'comparison') => (key === 'comparison' ? COMPARISON_TOGGLE_ID : `${panelId}-${key}`)
  // Lists and cards use the width; running text keeps to the reading column, and in the
  // summaries only the text does, so their date line ends at the same right edge as the others.
  const shown: Part | null = view ? null : state.kind === 'recording' ? 'notes' : part
  const wide = shown === 'summary' || shown === 'actions' || shown === 'others' || shown === 'decisions' || shown === 'standup'
  const openItems = openCount(useActionItems({ meeting_id: meeting.id }).data)
  const toDecide = (useMeetingDecisions(meeting.id).data?.found ?? []).filter((line) => !line.outcome).length
  const toChoose = detail.comparison ? openChoices((version.shown ?? detail.comparison).disagreements).open : 0
  const summaryTab: TabItem<Part | 'comparison'>[] = meeting.recorded ? [{ key: 'summary', label: 'Summary', id: tabId('summary') }] : []
  const itemsTab: TabItem<Part | 'comparison'> = {
    key: 'actions',
    label: 'Action items',
    // With only the first tabs there is room for the whole name.
    short: othersTab || standupSeries ? 'Actions' : undefined,
    count: openItems,
    countLabel: `${String(openItems)} open`,
    id: tabId('actions'),
  }
  const combinedTab: TabItem<Part | 'comparison'> = {
    key: 'others',
    label: 'Combined summary',
    short: 'Combined',
    count: detail.other_notes?.length,
    id: tabId('others'),
  }
  // While recording there is only the notepad.
  const tabs: TabItem<Part | 'comparison'>[] =
    state.kind === 'recording'
      ? []
      : [
          ...summaryTab,
          itemsTab,
          ...(othersTab ? [combinedTab] : []),
          { key: 'decisions' as const, label: 'Decisions', count: toDecide, countLabel: `${String(toDecide)} to go through`, id: tabId('decisions') },
          ...(standupSeries ? [{ key: 'standup' as const, label: 'Standup', id: tabId('standup') }] : []),
          ...(detail.comparison ? [{ key: 'comparison' as const, label: 'Differences', count: toChoose, countLabel: `${String(toChoose)} left to choose`, id: tabId('comparison') }] : []),
        ]
  const selectedTab = tabs.length === 0 ? null : comparisonOpen ? 'comparison' : part
  const selectTab = (key: Part | 'comparison') => {
    if (key === 'comparison') {
      onShowView('comparison')
      return
    }
    setPicked(key)
    if (key === 'others') setOthersOpened(true)
    if (view) onShowView(null)
  }

  const focusTab = focus?.tab
  const focusLine = focus?.line ?? null
  useEffect(() => {
    const note = focusTab === 'others' && focusLine != null ? document.getElementById(otherNoteId(focusLine)) : null
    const parts = { notes: notesRef, summary: summaryRef, others: othersRef, combined: combinedRef }
    const target = note ?? (focusTab && focusTab !== 'transcript' && focusTab !== 'comparison' && focusTab !== 'ask' && focusTab !== 'decisions' ? parts[focusTab].current : null)
    const page = pageRef.current
    // Only the page scrolls: scrollIntoView would also shift the hidden overflow of the frame around
    // it when the part sits near the end.
    if (!target || !page) return
    // The tab row stays on top of the page, so the part starts under it.
    const tabRow = page.querySelector<HTMLElement>('[data-tabs]')?.parentElement?.offsetHeight ?? 0
    const margin = tabRow + (parseFloat(getComputedStyle(target).scrollMarginTop) || 0)
    page.scrollTop += target.getBoundingClientRect().top - page.getBoundingClientRect().top - margin
  }, [focusTab, focusLine])

  // The comparison starts at its top; focus goes to it when it opens, or back to its tab (not when a
  // transcript hit or Ask closed it, nor when a tab was chosen, which keeps the focus).
  const wasView = useRef(view)
  useEffect(() => {
    const before = wasView.current
    if (before === view) return
    wasView.current = view
    if (pageRef.current) pageRef.current.scrollTop = 0
    const onTab = document.activeElement?.getAttribute('role') === 'tab'
    if (view === 'comparison') {
      // Arrow keys along the tab row keep the focus there.
      if (!onTab) comparisonHeading.current?.focus()
    } else if (focusTab == null && !onTab) {
      document.getElementById(COMPARISON_TOGGLE_ID)?.focus()
    }
  }, [view, focusTab])

  return (
    <>
      <MeetingTopBar detail={detail} onError={setActionError} flash={flash} onFlash={setFlash}>
        <MeetingActions
          detail={detail}
          state={state}
          drawerOpen={drawerOpen}
          onToggleDrawer={onToggleDrawer}
          notesBeside={state.kind === 'recording' ? null : notesOpen}
          onToggleNotes={onToggleNotes}
          askOpen={state.kind === 'recording' ? null : askOpen}
          onToggleAsk={() => onShowView(askOpen ? null : 'ask')}
          onAddOthersNotes={
            state.kind === 'recording' || othersTab
              ? null
              : () => {
                  selectTab('others')
                  setAddingOthers(addingOthers + 1)
                }
          }
          answering={answering}
          onDelete={() => onDelete(meeting.id, meeting.title)}
          onError={setActionError}
          onFlash={setFlash}
        />
      </MeetingTopBar>
      <span className="visually-hidden" role="status">
        {announcement}
      </span>
      <article ref={pageRef} className={cx(styles.scroll, 'enter')} aria-labelledby="meeting-title">
        <div>
          <TitleEditor title={meeting.title} language={meeting.text_language ?? null} onSave={(title) => rename.mutateAsync({ title })} />
          <div className={styles.meta} id={MEETING_STATE_ID} tabIndex={-1}>
            <StartTimeEditor startedAt={meeting.started_at} onSave={(started_at) => update.mutateAsync({ started_at })} />
            <StatusMeta state={state} recorder={liveRecording?.state} left={left} waitsForOther={waitsForOther} />
            {liveRecording?.state === 'recording' && <Tracks status={liveRecording} />}
            {!meeting.recorded ? (
              <span>No recording</span>
            ) : (
              !busy && (
                <>
                  {meeting.duration_ms != null && <span className="num">{formatLength(meeting.duration_ms)}</span>}
                  {language && (isProcessed(state) ? <MeetingLanguage meeting={meeting} name={language} /> : <span>{language}</span>)}
                </>
              )
            )}
            {meeting.has_audio && state.kind === 'done' && (
              <span title="Deleted automatically after the retention time in Settings">Audio kept on this PC</span>
            )}
            {meeting.archived && <span>Archived</span>}
            {meeting.keep && <span title="Never archived or deleted by the rules for old meetings">Protected</span>}
          </div>
          {language && second && isProcessed(state) && (
            <p className={styles.partNote}>
              Part of this meeting seems to be in {second}. All of it is written in {language}, so that part can have mistakes.
            </p>
          )}
          {sleeps.length > 0 && <p className={styles.partNote}>{sleptText(sleeps, isProcessed(state))}</p>}
          <MeetingDetails detail={detail} state={state} />
          {settings?.remind_to_tell_others && (liveRecording?.state === 'recording' || liveRecording?.state === 'paused') && (
            <TellOthers
              meetingId={meeting.id}
              onCopied={() => setFlash({ text: NOTICE_COPIED })}
              onError={setActionError}
              focusAfter={focusState}
            />
          )}
          {state.kind === 'processing' && (
            <div className={styles.progress}>
              <ProgressBar value={state.progress} label="Processing progress" working={!state.measured} />
            </div>
          )}
          {canStop && (
            <StopTranscription meetingId={meeting.id} waiting={state.kind === 'queued'} again={state.again != null} />
          )}
          {state.kind === 'failed' && state.stopped && <StoppedLine meetingId={meeting.id} job={meeting.job} />}
          {state.kind === 'failed' && !state.stopped && <FailureLine detail={detail} state={state} />}
          {(actionError ?? update.error) && (
            <p className={styles.problem} role="alert">
              {actionError ?? `Not saved: ${errorText(update.error)}`}
            </p>
          )}

          {meeting.series_id != null && <SinceLastTime meeting={meeting} startOpen={detail.summary == null} />}

          {tabs.length > 0 && (
            <div className={styles.tabRow}>
              <Tabs label="Parts of the meeting" tabs={tabs} selected={selectedTab} onSelect={selectTab} panelId={panelId} />
            </div>
          )}

          <div
            id={panelId}
            className={cx(styles.panel, wide && styles.panelWide)}
            role={selectedTab ? 'tabpanel' : undefined}
            aria-labelledby={selectedTab ? tabId(selectedTab) : undefined}
          >
            {comparisonOpen && (
              <ComparisonView
                detail={detail}
                liveJob={liveJob}
                version={version}
                onOpenLine={(line) => onOpenLine('comparison', line)}
                headingRef={comparisonHeading}
              />
            )}
            {/* The parts stay mounted, so text typed in one survives a look at another. */}
            {state.kind === 'recording' && (
              <div className={styles.part}>
                <NotesSection ref={notesRef} meetingId={meeting.id} saved={detail.note} recording />
              </div>
            )}
            {state.kind !== 'recording' && (
              <>
                {meeting.recorded && (
                  <div className={styles.part} hidden={shown !== 'summary'}>
                    <SummarySection ref={summaryRef} detail={detail} state={state} searchPhrases={searchPhrases} />
                  </div>
                )}
                <div className={styles.part} hidden={shown !== 'actions'}>
                  <ActionItemsBlock meetingId={meeting.id} hasSummary={detail.summary != null} />
                </div>
                <div className={styles.part} hidden={shown !== 'decisions'}>
                  {shown === 'decisions' && <DecisionsBlock meeting={meeting} />}
                </div>
                {standupSeries && (
                  <div className={styles.part} hidden={shown !== 'standup'}>
                    {shown === 'standup' && <StandupBlock meeting={meeting} hasSummary={detail.summary != null} />}
                  </div>
                )}
                <div className={styles.part} hidden={shown !== 'others'}>
                  {detail.comparison && (
                    <CompareResult
                      ref={combinedRef}
                      detail={{ ...detail, comparison: detail.comparison }}
                      liveJob={liveJob}
                      version={version}
                      paused={state.kind === 'comparing'}
                    />
                  )}
                  <OtherNotesSection ref={othersRef} detail={detail} liveJob={liveJob} addAsked={addingOthers} />
                </div>
              </>
            )}
          </div>
        </div>
      </article>
    </>
  )
}

interface StatusProps {
  state: MeetingState
  recorder: RecordingStatus['state'] | undefined
  left: string | null
  /** Another meeting is being worked on, so this one waits for it. */
  waitsForOther: boolean
}

function StatusMeta({ state, recorder, left, waitsForOther }: StatusProps) {
  switch (state.kind) {
    case 'recording':
      return recorder === 'paused' || recorder === 'stopped' ? (
        <span>{recorder === 'paused' ? 'Recording paused' : 'Recording stopped'}</span>
      ) : (
        <span className={styles.recordingNow}>
          <span className={styles.liveDot} aria-hidden="true" />
          Recording now
        </span>
      )
    case 'queued': {
      if (state.model) return <span>The summary waits for the model, which is being downloaded</span>
      const what = state.redo
        ? 'Summary redo queued'
        : state.again
          ? `Queued to be transcribed again in ${state.again}`
          : state.labels
            ? 'Speaker labels queued'
            : waitsForOther
              ? 'Queued'
              : 'Getting ready'
      return (
        <span>
          {what}
          {waitsForOther && ', starts after the current meeting'}
        </span>
      )
    }
    case 'processing': {
      const what = state.redo ? 'Redoing the summary' : state.labels ? `Adding speaker labels: ${state.step.toLowerCase()}` : state.step
      const detail = state.detail ? state.detail.charAt(0).toLowerCase() + state.detail.slice(1) : ''
      return <span className="num">{workingText(what, [detail, left].filter(Boolean).join(', '), state.measured)}</span>
    }
    default:
      return null
  }
}

/** A silent track is a real failure, so it is said in plain text, not muted. */
function Tracks({ status }: { status: RecordingStatus }) {
  const { text, missing } = recordedTracks(status)
  if (!missing) return <span>{text}</span>
  return (
    <span className={styles.trackMissing}>
      <span className={styles.warmDot} aria-hidden="true" />
      {text}
    </span>
  )
}

/** The line under the title says what the button that was pressed has started. */
const focusState = () => document.getElementById(MEETING_STATE_ID)?.focus({ preventScroll: true })

/** Transcribing can take longer than the meeting on a PC without fitting graphics, so it can be put off. */
function StopTranscription({ meetingId, waiting, again }: { meetingId: number; waiting: boolean; again: boolean }) {
  const stop = useStopTranscription(meetingId)
  const place = useFocusAfter(focusState)
  return (
    <div ref={place} className={styles.stop}>
      <Button size="sm" onClick={() => stop.mutate()} busy={stop.isPending}>
        {stop.isPending ? 'Stopping…' : waiting ? (again ? 'Do not transcribe again' : 'Do not transcribe now') : 'Stop transcribing'}
      </Button>
      {stop.error && <p className={styles.problem}>{errorText(stop.error)}</p>}
    </div>
  )
}

/** Beside a new try with the service: nothing is done on this PC instead by itself, and nothing sent. */
function TranscribeHere({ job, retry }: { job: Job | null | undefined; retry: ReturnType<typeof useRetryMeeting> }) {
  const service = soundTo(useSettings().data)
  if (!service || job?.step !== 'transcribe' || job.on_this_pc) return null
  return (
    <Button size="sm" title="No sound of this meeting is sent" onClick={() => retry.mutate('here')} disabled={retry.isPending}>
      Transcribe on this PC
    </Button>
  )
}

function StoppedLine({ meetingId, job }: { meetingId: number; job: Job | null | undefined }) {
  const service = soundTo(useSettings().data)
  const retry = useRetryMeeting(meetingId)
  const openSettings = use(OpenSettingsContext)
  const place = useFocusAfter(focusState)
  return (
    <section ref={place} className={styles.failure} aria-label="Status">
      <p>Transcription stopped. The recording is kept, so you can transcribe it later, from the beginning.</p>
      <div className={styles.failureActions}>
        <Button size="sm" variant="accent" onClick={() => retry.mutate()} busy={retry.isPending}>
          {retry.isPending ? 'Starting…' : service && !job?.on_this_pc ? `Transcribe with ${service.name}` : 'Transcribe now'}
        </Button>
        <TranscribeHere job={job} retry={retry} />
        <Button size="sm" onClick={() => openSettings('transcription')}>
          {service ? 'Change in Settings' : 'Change speech model'}
        </Button>
      </div>
      {retry.error && <p className={styles.problem}>{errorText(retry.error)}</p>}
    </section>
  )
}

/** A red box under the title: what failed, why, and a retry. The transcript and notes stay usable. */
function FailureLine({ detail, state }: { detail: MeetingDetail; state: Extract<MeetingState, { kind: 'failed' }> }) {
  const place = useFocusAfter(focusState)
  return (
    <section ref={place} className={cx(styles.failure, styles.failed)} aria-label="Status">
      <p>{failureText(state, detail.meeting)}</p>
      {state.redo ? (
        <RedoAgain detail={detail} failedEngine={state.engine} />
      ) : (
        <Retry detail={detail} engine={state.engine} canChange={state.summary} />
      )}
    </section>
  )
}

/** A retry sends to where the engine points now, so a moved address is named on the button. `canChange`: only the
 * summary is missing, and the engine may be the reason. */
function Retry({ detail, engine, canChange }: { detail: MeetingDetail; engine: EngineName; canChange: boolean }) {
  const { id, job } = detail.meeting
  const update = useUpdateMeeting(id)
  const retry = useRetryMeeting(id)
  const engines = useEngines()
  const [picked, setPicked] = useState<EngineName | null>(null)
  const service = soundTo(useSettings().data)
  const again = job?.step === 'transcribe' && !job.on_this_pc ? service : null
  const changed = picked != null && picked !== engine
  const moved = changed ? null : movedDestination(job?.destination, findEngine(engines.data, engine))
  const busy = update.isPending || retry.isPending
  const error = update.error ?? retry.error
  const pick = (name: EngineName) => {
    // What went wrong with the one before says nothing about this one.
    update.reset()
    setPicked(name)
  }
  const run = () => {
    if (changed) update.mutate({ engine: picked }, { onSuccess: () => retry.mutate() })
    else retry.mutate()
  }
  return (
    <>
      <div className={styles.failureActions}>
        <Button size="sm" onClick={run} busy={busy}>
          {busy ? 'Retrying…' : again ? `Retry with ${again.name}` : moved ? retryLabel(moved) : 'Retry'}
        </Button>
        <TranscribeHere job={job} retry={retry} />
        {canChange && <EngineMenu value={picked ?? engine} onChange={pick} label="Engine for the new try" />}
      </div>
      {error && <p className={styles.problem}>{errorText(error)}</p>}
    </>
  )
}

/** A failed redo is not retried as it was: the engine may be the reason, so it can be changed. */
function RedoAgain({ detail, failedEngine }: { detail: MeetingDetail; failedEngine: EngineName }) {
  const redo = useRedoSummary(detail.meeting.id)
  const [picked, setPicked] = useState<EngineName | null>(null)
  const engine = picked ?? failedEngine
  return (
    <>
      <div className={styles.failureActions}>
        <Button size="sm" onClick={() => redo.mutate({ engine })} busy={redo.isPending}>
          {redo.isPending ? 'Queuing…' : 'Try again'}
        </Button>
        <EngineMenu value={engine} onChange={setPicked} label="Engine for the new try" />
      </div>
      {redo.error && <p className={styles.problem}>{errorText(redo.error)}</p>}
    </>
  )
}

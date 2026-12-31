import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { createPortal } from 'react-dom'
import { useCreateMeeting, useDevices, useLiveState, useMeeting, useMeetings, useRecordingControls, useSettings, useSetup, useTags } from '../api/queries'
import type { RecordAs } from '../api/types'
import { ResizeHandle } from '../components/ResizeHandle'
import { ActionItemsPage } from '../features/actionItems/ActionItemsPage'
import { DecisionLogPage } from '../features/decisions/DecisionLogPage'
import { StandupLogPage } from '../features/standups/StandupLogPage'
import { FirstRunSetup } from '../features/engines/FirstRunSetup'
import { DeleteToast } from '../features/meeting/DeleteToast'
import { AskPanel } from '../features/meeting/AskView'
import type { SetupNote } from '../features/home/FirstHome'
import { MeetingPane } from '../features/meeting/MeetingPane'
import { useNoteDrafts } from '../features/meeting/noteDraftsContext'
import { NotesPanel } from '../features/meeting/NotesPanel'
import { TranscriptDrawer } from '../features/meeting/TranscriptDrawer'
import { DRAWER_OVERLAY_QUERY } from '../features/meeting/transcriptToggle'
import { quickCompares } from '../features/meeting/quickCompares'
import { usePendingDeletes, usePendingDeletesState } from '../features/meeting/pendingDeletesContext'
import { RecordButton } from '../features/recording/RecordButton'
import { RecordingPill } from '../features/recording/RecordingPill'
import { barFloats, isRecording } from '../features/recording/recorderKind'
import { ImportAudioDialog } from '../features/recording/ImportAudioDialog'
import { useUpdateProgressEvents } from '../features/updates/useUpdate'
import { SettingsPage } from '../features/settings/SettingsPage'
import { WhatsNew } from '../features/updates/ReleaseNotes'
import { SearchBox } from '../features/sidebar/SearchBox'
import { SEARCH_INPUT_ID } from '../features/sidebar/searchFocus'
import { Sidebar } from '../features/sidebar/Sidebar'
import {
  publishBarToggle,
  readBarSlot,
  SIDEBAR_FOLD_ID,
  SIDEBAR_FOLDED_KEY,
  SIDEBAR_ID,
  SIDEBAR_OVERLAY_QUERY,
  SIDEBAR_SHOW_ID,
  SidebarToggleContext,
  subscribeBarSlot,
  TITLEBAR_SIDEBAR_ID,
} from '../features/sidebar/sidebarToggle'
import { filterWords, filtersToQuery, NO_FILTERS, withoutMissingTag, type Filters } from '../lib/filters'
import { PANE_LIMITS, usePaneWidths } from '../lib/paneWidths'
import { hasRetention } from '../lib/retention'
import { parsePhrases, type HitFocus } from '../lib/search'
import { isDesktop, isPhone } from '../lib/system'
import { liveJobsByMeeting } from '../lib/status'
import { useLeaving } from '../lib/useLeaving'
import { useMediaQuery } from '../lib/useMediaQuery'
import { useStoredFlag } from '../lib/useStoredFlag'
import { forgetOthersTold, markOthersTold } from '../lib/toldOthers'
import { cx } from '../lib/cx'
import { AskFirst } from '../phone/AskFirst'
import { CannotRecord } from '../phone/CannotRecord'
import { PhoneTabs, PhoneTools, type Tab } from '../phone/PhoneTabs'
import { canPickFile, pickAudioFile } from '../shell/shell'
import styles from './App.module.css'
import { OpenSettingsContext } from './openSettings'
import { listRoute, meetingsRoute, parseRoute, settingsRoute, type Route } from './route'
import { focusPage, focusSideMenu, isSwitchKey } from './switchPane'
import { useRoute } from './useRoute'
import { useTheme } from './useTheme'

export const DRAWER_KEY = 'meetingnotes.transcriptOpen'
const NOTES_KEY = 'meetingnotes.notesBeside'
const MAIN_ID = 'main'

const focusMain = () => document.getElementById(MAIN_ID)?.focus()
// The views beside the notes whose line chips open the transcript drawer.
const opensLine = (tab: HitFocus['tab'] | undefined): tab is 'comparison' | 'ask' => tab === 'comparison' || tab === 'ask'

const ARCHIVED_ONLY = { archived: 'only' } as const
const SIDE_OUT_MS = 200
// How long the panel beside the page takes to move out, as in TranscriptDrawer.module.css.
const DRAWER_OUT_MS = 200
const nothing = () => undefined

/** The part of a phone's app that a page belongs to. */
function tabOf(route: Route): Tab | null {
  if (route.view === 'settings') return null
  if (route.view === 'meetings') return route.list || route.meetingId != null ? 'meetings' : 'home'
  return route.view === 'standups' ? 'decisions' : route.view
}

export function App() {
  useUpdateProgressEvents()
  const [route, navigate] = useRoute()
  const [chosenFilters, setFilters] = useState<Filters>(NO_FILTERS)
  const [notice, setNotice] = useState<string | null>(null)
  // How the setup screen was left in this run; the first home page says so.
  const [setupNote, setSetupNote] = useState<SetupNote>(null)
  const [setupFocus, setSetupFocus] = useState(false)
  const setupFocused = useCallback(() => setSetupFocus(false), [])
  // The remembered choice is for the side-by-side drawer; as an overlay it starts closed.
  const phone = isPhone()
  const drawerOverlay = useMediaQuery(DRAWER_OVERLAY_QUERY) || phone
  const sidebarOverlay = useMediaQuery(SIDEBAR_OVERLAY_QUERY) || phone
  const [storedDrawer, setStoredDrawer] = useStoredFlag(DRAWER_KEY, true)
  const [overlayDrawer, setOverlayDrawer] = useState(false)
  const [storedNotes, setStoredNotes] = useStoredFlag(NOTES_KEY, false)
  // For the meeting shown, until another one is: chosen there, or because of how it was opened.
  const [notesHere, setNotesHere] = useState<{ meetingId: number | null; open: boolean; live?: boolean } | null>(null)
  const [addOthersAsked, setAddOthersAsked] = useState(0)
  const noteDrafts = useNoteDrafts()
  const drawerOpen = drawerOverlay ? overlayDrawer : storedDrawer
  const [sidebarWanted, setSidebarOpen] = useState(false)
  // On a phone the meetings and the sections of the settings are pages, so the address says it.
  const listPage = phone && ('list' in route || 'menu' in route)
  const sidebarOpen = phone ? listPage : sidebarWanted && sidebarOverlay
  // Folded away in a wide window; an overlay does not use the choice.
  const [foldChoice, setFolded] = useStoredFlag(SIDEBAR_FOLDED_KEY, false)
  // Settings keep their menu there: it is the only way between the sections.
  const folded = foldChoice && !sidebarOverlay && route.view !== 'settings'
  const [refused, setRefused] = useState(false)
  const [askingFirst, setAskingFirst] = useState<RecordAs | null>(null)
  const searchFirst = useRef(false)
  const { start: startRecorder } = useRecordingControls()
  const compareNotes = useCreateMeeting()
  const [importFile, setImportFile] = useState<string | null>(null)
  // An overlay left open must not come back by itself when the window narrows again.
  if (sidebarWanted && !sidebarOverlay) setSidebarOpen(false)
  if (overlayDrawer && !drawerOverlay) setOverlayDrawer(false)
  const setDrawerOpen = useCallback(
    (open: boolean) => {
      if (!drawerOverlay) {
        setStoredDrawer(open)
        return
      }
      // Two overlays never lie on top of each other.
      setOverlayDrawer(open)
      if (open) setSidebarOpen(false)
    },
    [drawerOverlay, setStoredDrawer],
  )
  const sidebarTrigger = useRef<HTMLElement | null>(null)
  const sidebarWasOpen = useRef(false)
  // Where F6 is going while the side menu comes or goes for it.
  const switchingTo = useRef<'menu' | 'page' | null>(null)
  // A settings section chosen in the overlay: its heading takes focus once the page can.
  const settingsSection = useRef<string | null>(null)
  const theme = useTheme()
  const live = useLiveState()
  const tags = useTags()
  const deletes = usePendingDeletes()
  const { pending } = usePendingDeletesState()
  const tagIds = useMemo(() => tags.data?.map((t) => t.id), [tags.data])
  const filters = useMemo(() => withoutMissingTag(chosenFilters, tagIds), [chosenFilters, tagIds])
  const query = useMemo(() => filtersToQuery(filters), [filters])
  const meetings = useMeetings(query)
  const liveJobs = useMemo(() => liveJobsByMeeting(live.snapshot?.jobs), [live.snapshot?.jobs])
  const recording = live.snapshot?.recording
  const idle = recording?.active === false
  useEffect(() => {
    if (idle) forgetOthersTold()
  }, [idle])

  // A meeting waiting to be deleted stays hidden, also when Back leads to it.
  const routeId = route.view === 'meetings' ? route.meetingId : null
  const selectedId = routeId != null && pending.some((p) => p.id === routeId) ? null : routeId
  const q = route.view === 'meetings' ? route.q : ''
  const focus = route.view === 'meetings' ? route.focus : null
  const searching = q.trim() !== ''
  const searchPhrases = useMemo(() => parsePhrases(q), [q])
  const detail = useMeeting(selectedId).data
  const selected = detail?.meeting ?? meetings.data?.find((m) => m.id === selectedId)
  // A meeting without a recording has no transcript to show.
  const drawerShown = route.view === 'meetings' && selectedId != null && drawerOpen && selected?.recorded !== false
  const listEmpty = meetings.data?.length === 0 && filters === NO_FILTERS
  // An empty list may only mean that every meeting is archived; that is no first run.
  const archiving = hasRetention(useSettings().data)
  const archivedCount = useMeetings(ARCHIVED_ONLY, listEmpty && archiving).data?.length
  const firstRun = listEmpty && (archivedCount ?? 0) === 0
  // Focus waits for the welcome page only while there is one to show.
  if (setupFocus && !firstRun) setSetupFocus(false)
  const setup = useSetup()
  const micAvailable = useDevices().data?.available
  // Not kept anywhere: "Set up later" lasts until the app starts again.
  const [setupLater, setSetupLater] = useState(false)
  const setupAsked = route.view === 'meetings' && selectedId == null && !setupLater
  const showSetup = setupAsked && setup.data?.setup_done === false
  // Nothing rather than the empty meetings page, which the setup screen could replace a moment later.
  const setupLoading = setupAsked && setup.isPending
  // Ask has the transcript's place while it is open.
  const askShown =
    route.view === 'meetings' && selectedId != null && focus?.tab === 'ask' && focus.line == null && selected != null && selected.status !== 'recording'
  const setNotesOpen = (open: boolean) => setNotesHere({ meetingId: selectedId, open })
  const closeNotes = () => {
    setNotesOpen(false)
    setOverlayDrawer(false)
    if (!drawerOverlay) setStoredNotes(false)
  }
  if (notesHere && notesHere.meetingId !== selectedId) setNotesHere(null)
  // Set once, so that a summary that arrives later does not close the notes being written.
  else if (detail && (!notesHere || notesHere.live || detail.meeting.status === 'recording')) {
    const { recorded, status } = detail.meeting
    const written = (noteDrafts.get(detail.meeting.id)?.text ?? detail.note).trim() !== ''
    if (status === 'recording') {
      if (!notesHere?.live) setNotesHere({ meetingId: selectedId, open: false, live: true })
    }
    // After Stop the notes stay on the screen, where somebody may be writing.
    else if (notesHere) setNotesOpen(written || !drawerOverlay)
    else if (!drawerOverlay) setNotesOpen(focus?.tab === 'notes' || storedNotes || (!detail.summary && (written || !recorded)))
    // Over the page, in a narrow window, only for a search hit, or where there is nothing but notes.
    else setNotesOpen(focus ? focus.tab === 'notes' : !recorded && !detail.comparison && !detail.other_notes?.length)
  }
  const notesOpen = notesHere?.meetingId === selectedId && notesHere.open
  // Notes, Ask and the transcript have one place, so one of them is open at a time.
  const notesShown = route.view === 'meetings' && selectedId != null && selected != null && selected.status !== 'recording' && notesOpen && !askShown
  const transcriptShown = drawerShown && !askShown && !notesShown
  const drawerBeside = (askShown || notesShown || drawerShown) && !drawerOverlay
  const leavingPanel = useLeaving(askShown ? 'ask' : notesShown ? 'notes' : transcriptShown ? 'transcript' : null, `${route.view} ${selectedId}`, DRAWER_OUT_MS)
  const { rootRef: appRef, layout: paneBounds, preview: previewPane, commit: commitPane } = usePaneWidths(
    !sidebarOverlay && !folded,
    // The panel keeps its width while it moves out.
    drawerBeside || (leavingPanel !== null && !drawerOverlay),
  )

  // A transcript hit opens the drawer at its line, as does a line opened from the comparison or ask view.
  const lineFocus = focus?.tab === 'transcript' || (opensLine(focus?.tab) && focus.line != null) ? focus : null
  const transcriptHit = lineFocus ? JSON.stringify(lineFocus) : null
  const [openedFor, setOpenedFor] = useState<string | null>(null)
  if (transcriptHit !== openedFor) {
    setOpenedFor(transcriptHit)
    if (transcriptHit) {
      setNotesOpen(false)
      if (!drawerOpen) setDrawerOpen(true)
    }
  }

  // The link or button that opened this page went away with the one before.
  const page = `${route.view} ${String(selectedId)}`
  const lastPage = useRef(page)
  useEffect(() => {
    if (lastPage.current === page) return
    lastPage.current = page
    if (document.activeElement === document.body) focusMain()
  }, [page])

  // The overlay sidebar takes focus when it opens and gives it back when it closes; a page that
  // changed underneath has lost its button, so focus goes to the page instead.
  useEffect(() => {
    if (sidebarOpen) {
      if (switchingTo.current === 'menu') focusSideMenu(SIDEBAR_ID)
      // On a phone this would bring up the keyboard each time the meetings are opened.
      else if (!isPhone() || searchFirst.current) document.getElementById(SEARCH_INPUT_ID)?.focus()
      searchFirst.current = false
    } else if (sidebarWasOpen.current) {
      const trigger = sidebarTrigger.current
      const heading = settingsSection.current && document.getElementById(`${settingsSection.current}-title`)
      settingsSection.current = null
      if (switchingTo.current === 'page') focusPage(MAIN_ID)
      else if (heading) heading.focus()
      else if (trigger?.isConnected) trigger.focus()
      // After a delete, Undo has it already.
      else if (!overlayDrawer && !document.getElementById(MAIN_ID)?.contains(document.activeElement)) focusMain()
    }
    sidebarWasOpen.current = sidebarOpen
    switchingTo.current = null
  }, [sidebarOpen, overlayDrawer])
  // A time in an answer swaps the Ask panel for the transcript; focus would otherwise be lost with the panel.
  const focusTranscript = useRef(false)
  // Set by the Notes button: notes that open by themselves leave the focus where it is.
  const focusNotes = useRef(false)
  useEffect(() => {
    if (!transcriptShown || !focusTranscript.current) return
    focusTranscript.current = false
    document.querySelector<HTMLElement>('aside[aria-label="Transcript"] [data-close]')?.focus()
  }, [transcriptShown])
  // After the side menu is folded away or brought back by its button, focus goes to the other button.
  const foldFocus = useRef<string | null>(null)
  useEffect(() => {
    if (switchingTo.current === 'menu') focusSideMenu(SIDEBAR_ID)
    else if (foldFocus.current) document.getElementById(foldFocus.current)?.focus()
    foldFocus.current = null
    switchingTo.current = null
  }, [folded])
  const [leaving, setLeaving] = useState(false)
  const leavingTimer = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearTimeout(leavingTimer.current), [])
  const fold = (away: boolean, focusId: string | null) => {
    foldFocus.current = focusId
    if (!away || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      setFolded(away)
      return
    }
    // The menu slides out first; SIDE_OUT_MS is the length of that in Sidebar.module.css.
    setLeaving(true)
    leavingTimer.current = window.setTimeout(() => {
      setLeaving(false)
      setFolded(true)
    }, SIDE_OUT_MS)
  }
  const sidebarToggle = {
    open: sidebarOpen,
    away: sidebarOverlay ? ('overlay' as const) : folded ? ('folded' as const) : null,
    show: () => {
      if (!sidebarOverlay) {
        fold(false, isDesktop() ? TITLEBAR_SIDEBAR_ID : SIDEBAR_FOLD_ID)
        return
      }
      sidebarTrigger.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
      setOverlayDrawer(false)
      setNotesOpen(false)
      if (phone) {
        navigate(listRoute(q))
        return
      }
      if (askShown) showView(null)
      setSidebarOpen(true)
    },
  }
  // The desktop window has one button for the menu, in its title bar; the page has none of its own.
  const inBar = isDesktop()
  const barShown = sidebarOverlay ? sidebarOpen : !folded
  const barToggle = useRef<() => void>(() => undefined)
  useEffect(() => {
    barToggle.current = () => {
      if (!barShown) sidebarToggle.show()
      else if (sidebarOverlay) setSidebarOpen(false)
      else fold(true, TITLEBAR_SIDEBAR_ID)
    }
  })
  const switchPane = useRef<() => void>(() => undefined)
  useEffect(() => {
    switchPane.current = () => {
      if (document.getElementById(SIDEBAR_ID)?.contains(document.activeElement)) {
        if (!sidebarOpen) focusPage(MAIN_ID)
        else {
          switchingTo.current = 'page'
          setSidebarOpen(false)
        }
      } else if (sidebarToggle.away && !sidebarOpen) {
        switchingTo.current = 'menu'
        sidebarToggle.show()
      } else focusSideMenu(SIDEBAR_ID)
    }
  })
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!isSwitchKey(event)) return
      event.preventDefault()
      // Not behind a dialog, which keeps the keyboard.
      if (!event.repeat && !document.querySelector('dialog[open]')) switchPane.current()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  const settingsShown = route.view === 'settings' && !sidebarOverlay
  useEffect(() => {
    if (!inBar) return
    publishBarToggle(settingsShown ? null : { shown: barShown, toggle: () => barToggle.current() })
  }, [inBar, settingsShown, barShown])
  useEffect(() => () => publishBarToggle(null), [])

  const openMeeting = (id: number | null, hit: HitFocus | null = null) => {
    // The page under the sidebar changes, so its button is about to go.
    if (sidebarOpen) sidebarTrigger.current = null
    if (id !== selectedId) setOverlayDrawer(false)
    setNotice(null)
    setSidebarOpen(false)
    // Also when the same hit is chosen again after the drawer was closed.
    if (hit?.tab === 'transcript' || (opensLine(hit?.tab) && hit.line != null)) {
      setNotesHere({ meetingId: id, open: false })
      setDrawerOpen(true)
    }
    if (hit?.tab === 'notes') setNotesHere({ meetingId: id, open: true })
    navigate(meetingsRoute(id, q, hit))
  }
  const leaveMeeting = (message: string | null) => {
    navigate(meetingsRoute(null, q))
    setNotice(message)
  }
  // Runs after the debounce, so it reads the route as it is then, not as it was at the last render.
  const search = (next: string) => {
    const now = parseRoute(window.location.hash)
    const open = now.view === 'meetings' ? now : null
    // The results show in the side menu.
    if (next.trim() && folded) fold(false, null)
    if (isPhone()) {
      navigate(listRoute(next), { replace: true })
      return
    }
    navigate(meetingsRoute(open?.meetingId ?? null, next, open?.focus ?? null), { replace: true })
  }
  const openPage = (to: Route) => {
    if (sidebarOpen) sidebarTrigger.current = null
    setSidebarOpen(false)
    navigate(to)
  }
  // The setup screen stays calm; a recording that runs anyway keeps its controls.
  const recorderShown = !showSetup || recording?.active === true
  // Why an earlier start failed is old news once a recording runs, also one started from the tray.
  const recordingRuns = isRecording(live)
  const startFailed = startRecorder.isError
  const forgetStart = startRecorder.reset
  useEffect(() => {
    if (recordingRuns && startFailed) forgetStart()
  }, [recordingRuns, startFailed, forgetStart])
  // Only what is over: a start still under way has to be able to say that it failed.
  const forgetFailures = () => {
    if (startRecorder.isError) startRecorder.reset()
    if (compareNotes.isError) compareNotes.reset()
  }
  // As New recording itself: only with the service in touch, a microphone, and nothing recording.
  const canRecord =
    recorderShown && live.link === 'fresh' && micAvailable !== false && !startRecorder.isPending && !(recording?.active === true && recording.state !== 'stopped')
  const startRecording = (how?: RecordAs, told = false) => {
    if (sidebarOpen) sidebarTrigger.current?.focus()
    setSidebarOpen(false)
    forgetFailures()
    // No questions first: title, type, engine and speaker labels can all be changed on the meeting.
    startRecorder.mutate(how, {
      onSuccess: (status) => {
        if (status.meeting_id == null) return
        if (told) markOthersTold(status.meeting_id)
        openMeeting(status.meeting_id)
      },
    })
  }
  // A phone asks for the microphone first, and has no call where the others could be told in the chat.
  const record = (how?: RecordAs) => (phone ? setAskingFirst(how ?? {}) : startRecording(how))
  const startComparing = () => {
    forgetFailures()
    // Starts at once, like a recording: the title can be changed on the page.
    compareNotes.mutate(
      { title: 'Notes comparison' },
      {
        onSuccess: (meeting) => {
          quickCompares.add(meeting.id)
          openMeeting(meeting.id, { tab: 'others', line: null })
        },
      },
    )
  }
  const startImport = () => {
    forgetFailures()
    if (sidebarOpen) sidebarTrigger.current?.focus()
    setSidebarOpen(false)
    // The desktop window asks for the file first; a browser tab has only the typed path.
    if (!canPickFile()) setImportFile('')
    else
      void pickAudioFile()
        .then((picked) => {
          if (picked) setImportFile(picked)
        })
        .catch(() => setImportFile(''))
  }
  const showView = (view: 'comparison' | 'ask' | null) => {
    // Ask, the notes and the overlay transcript share a place: none comes back when the other closes.
    if (view === 'ask' || askShown) setOverlayDrawer(false)
    if (view === 'ask' && drawerOverlay) setNotesOpen(false)
    navigate(meetingsRoute(selectedId, q, view ? { tab: view, line: null } : null))
  }
  const openMeetings = () => {
    setSidebarOpen(false)
    if (route.view === 'meetings') return
    if (sidebarOpen) sidebarTrigger.current = null
    navigate(meetingsRoute(null, ''))
  }
  const openSettings = (section?: string) => {
    setSidebarOpen(false)
    navigate(settingsRoute(section))
  }
  const recordButton = (place: 'side' | 'bar') =>
    route.view !== 'settings' ? (
      <RecordButton
        live={live}
        place={place}
        offersRecording={recorderShown}
        onStart={record}
        starting={startRecorder.isPending}
        startError={startRecorder.error}
        onDismissError={forgetFailures}
        onOpenSettings={openSettings}
        onImport={startImport}
        onCreated={(id) => openMeeting(id)}
        onCompare={startComparing}
        comparing={compareNotes.isPending}
        compareError={compareNotes.error}
      />
    ) : null
  const menuAway = sidebarOverlay ? !sidebarOpen : folded
  const barRecord = menuAway ? recordButton('bar') : null
  const barSlot = useSyncExternalStore(subscribeBarSlot, readBarSlot)

  const changeFilters = (next: Filters) => {
    setFilters(next)
    // Settings give way to the list.
    if (route.view === 'settings') openMeeting(selectedId)
  }
  const searchProps = {
    query: q,
    onSearch: search,
    tags: tags.data ?? [],
    activeTagId: filters.tagId,
    filter: filterWords(filters, tags.data?.find((t) => t.id === filters.tagId)?.name),
    onPickTag: (tagId: number) => changeFilters({ ...filters, tagId }),
  }

  return (
    <OpenSettingsContext value={openSettings}>
      <SidebarToggleContext value={{ ...sidebarToggle, record: barRecord }}>
        {barSlot && barRecord && createPortal(barRecord, barSlot)}
        <div ref={appRef} className={styles.app}>
          {!folded && (
            <Sidebar
              open={sidebarOpen}
              leaving={leaving}
              onDelete={(id, title) => {
                // Undo is on the page, out of reach below the menu.
                if (sidebarOpen) sidebarTrigger.current = null
                setSidebarOpen(false)
                deletes.schedule(id, title)
                if (id === selectedId) leaveMeeting(null)
              }}
              onClose={() => setSidebarOpen(false)}
              onFold={sidebarOverlay || inBar ? null : () => fold(true, SIDEBAR_SHOW_ID)}
              recordButton={menuAway ? null : recordButton('side')}
              handle={
                !sidebarOverlay && !leaving ? (
                  <ResizeHandle
                    label="Resize meeting list"
                    growsTo="right"
                    {...paneBounds.sidebar}
                    initial={PANE_LIMITS.sidebar.initial}
                    className={styles.sidebarHandle}
                    onPreview={(width) => previewPane('sidebar', width)}
                    onCommit={(width) => commitPane('sidebar', width)}
                  />
                ) : null
              }
              meetingsOpen={route.view === 'meetings'}
              onOpenMeetings={openMeetings}
              filters={filters}
              onFiltersChange={changeFilters}
              onOpenSettings={() => openSettings()}
              settingsSection={route.view === 'settings' ? route.section : null}
              // Replaced, so Back leaves Settings instead of walking through its sections.
              onSettingsSection={(id) => {
                if (sidebarOpen) settingsSection.current = id
                setSidebarOpen(false)
                navigate(settingsRoute(id), { replace: !phone })
              }}
              onLeaveSettings={() => openMeeting(selectedId)}
              actionItemsOpen={route.view === 'action-items'}
              onOpenActionItems={() => openPage({ view: 'action-items' })}
              decisionsOpen={route.view === 'decisions'}
              onOpenDecisions={() => openPage({ view: 'decisions', seriesId: null })}
              standupsOpen={route.view === 'standups'}
              onOpenStandups={() => openPage({ view: 'standups' })}
              search={sidebarOverlay ? <SearchBox {...searchProps} place="side" onShow={sidebarOpen ? null : sidebarToggle.show} /> : null}
              query={q}
              onClearSearch={() => search('')}
              meetings={meetings}
              archivedCount={listEmpty ? (archivedCount ?? 0) : 0}
              liveJobs={liveJobs}
              queue={live.snapshot?.jobs}
              recording={recording}
              selectedId={selectedId}
              selectedFocus={focus}
              onOpen={openMeeting}
            />
          )}
          {sidebarOpen && !phone && <div className={styles.backdrop} aria-hidden="true" onClick={() => setSidebarOpen(false)} />}
          <main
            id={MAIN_ID}
            className={cx(styles.main, drawerBeside && styles.drawerBeside, barFloats(live) && styles.withBar)}
            tabIndex={-1}
            // On a phone the list lies over the page, but Undo and the recording bar stay in reach.
            inert={sidebarOpen && !phone}
            data-covered={(phone && sidebarOpen) || undefined}
          >
            {!sidebarOverlay && <SearchBox {...searchProps} place="top" aboveDrawer={drawerBeside} overMeeting={selectedId != null} />}
            {phone && !listPage && (selectedId == null || route.view !== 'meetings') && route.view !== 'settings' && !showSetup && (
              <PhoneTools
                onSearch={() => {
                  searchFirst.current = true
                  navigate(listRoute())
                }}
              />
            )}
            <div key={route.view} className={cx(styles.column, 'enter')}>
              {route.view === 'settings' ? (
                <SettingsPage theme={theme} section={route.section} />
              ) : route.view === 'action-items' ? (
                <ActionItemsPage />
              ) : route.view === 'standups' ? (
                <StandupLogPage />
              ) : route.view === 'decisions' ? (
                <DecisionLogPage
                  seriesId={route.seriesId}
                  onSeries={(id) => navigate({ view: 'decisions', seriesId: id }, { replace: true })}
                />
              ) : setupLoading ? null : showSetup && setup.data ? (
                <FirstRunSetup
                  setup={setup.data}
                  onDone={() => {
                    setSetupNote('done')
                    // Before the first meeting the welcome page says it; with meetings, a line does.
                    if (firstRun) setSetupFocus(true)
                    else {
                      setNotice('Setup is done. Start a meeting with New recording.')
                      focusMain()
                    }
                  }}
                  onLater={() => {
                    setSetupLater(true)
                    setSetupNote('later')
                    if (firstRun) setSetupFocus(true)
                    else setNotice('Summaries need an engine. Set one up in Settings when you are ready.')
                  }}
                />
              ) : (
                <MeetingPane
                  meetingId={selectedId}
                  focus={focus}
                  searchPhrases={searching ? searchPhrases : []}
                  liveJob={selectedId != null ? liveJobs.get(selectedId) : undefined}
                  queue={live.snapshot?.jobs}
                  recording={recording}
                  listQuery={query}
                  firstRun={firstRun}
                  setupNote={setupNote}
                  setupFocus={setupFocus}
                  onSetupFocused={setupFocused}
                  onRecord={canRecord ? record : null}
                  onImport={startImport}
                  notice={notice}
                  onGone={leaveMeeting}
                  onDelete={(id, title) => {
                    deletes.schedule(id, title)
                    leaveMeeting(null)
                  }}
                  drawerOpen={drawerOpen && !askShown && !notesShown}
                  onToggleDrawer={() => {
                    if (askShown) showView(null)
                    if (notesShown) closeNotes()
                    else setNotesOpen(false)
                    setDrawerOpen(askShown || notesShown || !drawerOpen)
                  }}
                  notesOpen={notesShown}
                  onToggleNotes={() => {
                    if (askShown) showView(null)
                    // As with Ask, a transcript beside the page comes back when the notes close.
                    setOverlayDrawer(false)
                    setNotesOpen(!notesShown)
                    if (!drawerOverlay) setStoredNotes(!notesShown)
                    if (!notesShown) focusNotes.current = true
                  }}
                  addOthersAsked={addOthersAsked}
                  onOpenLine={(view, line) => openMeeting(selectedId, { tab: view, line })}
                  onShowView={showView}
                />
              )}
            </div>
            {recorderShown && <RecordingPill live={live} onFocusLost={focusMain} />}
            <ImportAudioDialog
              file={importFile}
              onClose={() => setImportFile(null)}
              onImported={(id) => {
                setImportFile(null)
                openMeeting(id)
              }}
            />
            <WhatsNew />
            <DeleteToast
              onUndone={(ids) => {
                // Another one that is open, or another page, stays where it is.
                if (ids.length === 1 && ids[0] != null && route.view === 'meetings' && selectedId == null) openMeeting(ids[0])
              }}
              focusAfter={focusMain}
            />
            {drawerBeside && (
              <ResizeHandle
                label={notesShown ? 'Resize notes' : 'Resize transcript'}
                growsTo="left"
                {...paneBounds.drawer}
                initial={PANE_LIMITS.drawer.initial}
                className={styles.drawerHandle}
                onPreview={(width) => previewPane('drawer', width)}
                onCommit={(width) => commitPane('drawer', width)}
              />
            )}
            {(askShown || leavingPanel === 'ask') && selectedId != null && (
              <AskPanel
                key={selectedId}
                meetingId={selectedId}
                queueBusy={live.snapshot?.jobs.some((j) => j.state === 'running') ?? false}
                overlay={drawerOverlay}
                leaving={leavingPanel === 'ask'}
                onClose={leavingPanel === 'ask' ? nothing : () => showView(null)}
                onOpenLine={(line) => {
                  focusTranscript.current = true
                  openMeeting(selectedId, { tab: 'transcript', line })
                }}
              />
            )}
            {(notesShown || leavingPanel === 'notes') && selectedId != null && (
              <NotesPanel
                key={selectedId}
                meetingId={selectedId}
                leaving={leavingPanel === 'notes'}
                focusFirstRef={focusNotes}
                onClose={leavingPanel === 'notes' ? nothing : closeNotes}
                overlay={drawerOverlay}
                onAddOthersNotes={() => {
                  // The form is on the page, below the notes.
                  if (drawerOverlay) closeNotes()
                  setAddOthersAsked(addOthersAsked + 1)
                }}
              />
            )}
            {(transcriptShown || leavingPanel === 'transcript') && selectedId != null && (
              <TranscriptDrawer
                key={selectedId}
                meetingId={selectedId}
                focusLine={lineFocus?.line ?? null}
                searchPhrases={searching ? searchPhrases : []}
                liveJob={liveJobs.get(selectedId)}
                snapshot={live.snapshot}
                overlay={drawerOverlay}
                leaving={leavingPanel === 'transcript'}
                onClose={leavingPanel === 'transcript' ? nothing : () => setDrawerOpen(false)}
              />
            )}
          </main>
          {phone && (
            <PhoneTabs
              current={tabOf(route)}
              onRecord={startRecorder.isPending ? null : canRecord ? () => record() : () => setRefused(true)}
              recordingId={recording && isRecording(live) ? recording.meeting_id : null}
            />
          )}
          {phone && (refused || startRecorder.isError) && (
            <CannotRecord
              live={live}
              error={startRecorder.error}
              onClose={() => {
                setRefused(false)
                forgetFailures()
              }}
            />
          )}
          {askingFirst && (
            <AskFirst
              how={askingFirst}
              onCancel={() => setAskingFirst(null)}
              onStart={(how, told) => {
                setAskingFirst(null)
                startRecording(how, told)
              }}
            />
          )}
        </div>
      </SidebarToggleContext>
    </OpenSettingsContext>
  )
}

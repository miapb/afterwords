import { useEffect, useRef, useState } from 'react'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { MAX_PICTURE_BYTES, toBase64, TOO_LARGE } from '../lib/pictures'
import { toOffsetIso } from '../lib/dates'
import { playWav } from '../lib/playClip'
import { withChoices } from '../lib/compare'
import { isGone } from '../lib/pendingDeletes'
import { needsName } from '../lib/speakers'
import { liveLink, type LiveLink } from '../lib/status'
import { api, CALENDAR_TIMEOUT_MS, IMPORT_TIMEOUT_MS, timedFetch, TimeoutError } from './client'
import type {
  ActionItem,
  ActionItemCreate,
  ActionItemPatch,
  ActionItemsQuery,
  AudioDevices,
  BackupStatus,
  RestoreStatus,
  BatchExportRequest,
  CallAnswer,
  DecisionKind,
  Comparison,
  Disagreement,
  EngineName,
  EnginePatch,
  EngineStatus,
  ExportFormat,
  ExportPart,
  FilePart,
  RecordAs,
  RecordDecision,
  RecordDecisionByHand,
  SetAsideDecision,
  ImportAudio,
  MeetingDetail,
  MeetingPatch,
  MeetingsQuery,
  NewMeeting,
  QuestionThread,
  RetentionPreview,
  RetentionStatus,
  SearchResults,
  Settings,
  SettingsPatch,
  SpeechModelStatus,
  SpeechService,
  StandupUpdate,
  StateSnapshot,
  SummaryModelStatus,
  Template,
} from './types'

export const keys = {
  state: ['state'] as const,
  speechModel: ['speechModel'] as const,
  summaryModel: ['summaryModel'] as const,
  // Not under 'engines', which is asked again after each change: this one asks the hosted service.
  engineModels: (name: EngineName, baseUrl: string) => ['engineModels', name, baseUrl] as const,
  meetings: (query?: MeetingsQuery) => (query ? (['meetings', query] as const) : (['meetings'] as const)),
  search: (q: string, query: MeetingsQuery) => ['search', q, query] as const,
  meeting: (id: number) => ['meeting', id] as const,
  summaries: (id: number) => ['summaries', id] as const,
  summary: (id: number, summaryId: number) => ['summary', id, summaryId] as const,
  transcript: (id: number) => ['transcript', id] as const,
  tags: ['tags'] as const,
  series: ['series'] as const,
  seriesDecisions: (id: number) => ['series', id, 'decisions'] as const,
  // Under 'series', so every change to a log or a meeting asks again.
  pendingDecisions: ['series', 'pending'] as const,
  earlierMeetings: (id: number) => ['series', 'earlier', id] as const,
  meetingDecisions: (id: number) => ['meeting', id, 'decisions'] as const,
  standupLog: ['series', 'standups'] as const,
  meetingStandup: (id: number) => ['meeting', id, 'standup'] as const,
  settings: ['settings'] as const,
  engines: ['engines'] as const,
  speechService: ['speechService'] as const,
  setup: ['setup'] as const,
  devices: ['devices'] as const,
  words: ['words'] as const,
  templates: ['templates'] as const,
  speakers: ['speakers'] as const,
  exportText: (id: number, format: ExportFormat, parts: readonly FilePart[]) =>
    ['export', id, format, [...parts]] as const,
  exportFolders: ['exportFolders'] as const,
  speechDevices: ['speechDevices'] as const,
  logseq: ['logseq'] as const,
  calendar: ['calendar'] as const,
  pictures: (id: number) => ['pictures', id] as const,
  // Its own root: a picture never changes, so a content refresh does not fetch it again.
  pictureData: (id: number, pictureId: number) => ['pictureData', id, pictureId] as const,
  compareInfo: (id: number) => ['compareInfo', id] as const,
  comparisons: (id: number) => ['comparisons', id] as const,
  comparison: (id: number, comparisonId: number) => ['comparison', id, comparisonId] as const,
  questions: (id: number) => ['questions', id] as const,
  backup: ['backup'] as const,
  restores: ['restore'] as const,
  restore: (folder: string) => ['restore', folder] as const,
  health: ['health'] as const,
  usage: (since: string | null, until: string | null) => ['usage', since, until] as const,
  meetingUsage: (id: number) => ['usage', 'meeting', id] as const,
  actionItems: (query?: ActionItemsQuery) => (query ? (['actionItems', query] as const) : (['actionItems'] as const)),
  people: ['people'] as const,
  retention: ['retention'] as const,
  retentionPreview: (archiveDays: number | null, deleteDays: number | null) =>
    ['retentionPreview', archiveDays, deleteDays] as const,
}

export const POLL_MS = 1000
const POLL_TIMEOUT_MS = 3000
/** It waits for a download to stop first. */
const REMOVE_MODEL_TIMEOUT_MS = 30_000
const CALENDAR_POLL_MS = 60_000

/** Everything that the state snapshot's `revision` covers. */
export function invalidateContent(queryClient: QueryClient) {
  for (const key of ['meetings', 'search', 'meeting', 'summaries', 'summary', 'transcript', 'tags', 'series', 'export', 'pictures', 'compareInfo', 'comparisons', 'comparison', 'questions', 'actionItems', 'people', 'usage', 'retention', 'retentionPreview']) {
    void queryClient.invalidateQueries({ queryKey: [key] })
  }
}

export interface Live {
  link: LiveLink
  /** The last good answer, however old. */
  snapshot: StateSnapshot | undefined
  /** When the last good answer came, in ms since the epoch. */
  heardAt: number | null
  error: unknown
}

/**
 * Polls the state snapshot, refetches content when its revision moves or the service comes back (then also
 * what failed meanwhile), and says how much the last answer can be trusted. A service that was only slow
 * has not been away: its revision says whether anything changed, and reading it all again keeps it slow.
 */
export function useLiveState(): Live {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: keys.state,
    queryFn: () => api((c) => c.GET('/events/state', { fetch: timedFetch(POLL_TIMEOUT_MS) })),
    refetchInterval: POLL_MS,
    refetchIntervalInBackground: true,
    retry: false,
  })

  const revision = query.data?.revision
  const seen = useRef<number | undefined>(undefined)
  useEffect(() => {
    if (revision === undefined) return
    if (seen.current !== undefined && seen.current !== revision) invalidateContent(queryClient)
    seen.current = revision
  }, [revision, queryClient])

  // The question is in a window of its own, and "Never ask for" there changes the settings.
  const asked = query.data?.call_question?.call_id
  const wasAsked = useRef(asked)
  useEffect(() => {
    if (wasAsked.current !== undefined && wasAsked.current !== asked) void queryClient.invalidateQueries({ queryKey: keys.settings })
    wasAsked.current = asked
  }, [asked, queryClient])

  const failing = query.isError
  const answered = query.isSuccess
  const failure = query.error
  const wasFailing = useRef(false)
  const wasGone = useRef(false)
  useEffect(() => {
    if (failing) wasFailing.current = true
    // Before the first answer no revision is known to tell a change by.
    if (failing && (!(failure instanceof TimeoutError) || seen.current === undefined)) wasGone.current = true
    // A new try before the first answer has neither failed nor been answered.
    if (!answered || !wasFailing.current) return
    const gone = wasGone.current
    wasFailing.current = false
    wasGone.current = false
    if (gone) invalidateContent(queryClient)
    // The revision does not cover the settings.
    void queryClient.invalidateQueries({ queryKey: keys.settings })
    // What was asked meanwhile has given up, and nothing else asks for it again. Not the models of an engine:
    // that sends the stored key, which only a person's action does.
    void queryClient.refetchQueries(
      { type: 'active', predicate: ({ queryKey, state }) => state.status === 'error' && queryKey[0] !== 'engineModels' },
      { cancelRefetch: false },
    )
  }, [failing, failure, answered, queryClient])

  // A hung poll changes nothing, so a clock keeps the age of the last answer current.
  const [startedAt] = useState(() => Date.now())
  const [now, setNow] = useState(startedAt)
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), POLL_MS)
    return () => window.clearInterval(timer)
  }, [])

  const heardAt = query.data ? query.dataUpdatedAt : null
  return {
    link: liveLink({ heardAt, failing, startedAt, now: Math.max(now, heardAt ?? 0) }),
    snapshot: query.data,
    heardAt,
    error: query.error,
  }
}

export function useMeetings(query: MeetingsQuery, enabled = true) {
  return useQuery({
    queryKey: keys.meetings(query),
    queryFn: () => api((c) => c.GET('/meetings', { params: { query } })),
    placeholderData: (previous) => previous,
    enabled,
  })
}

export const SEARCH_PAGE_SIZE = 20

/**
 * Search results, a page at a time. A query that changes cancels the request still running for the
 * previous one; the previous results stay on screen until the new ones come.
 */
export function useSearch(q: string, query: MeetingsQuery, enabled: boolean) {
  return useInfiniteQuery({
    queryKey: keys.search(q, query),
    queryFn: ({ pageParam, signal }): Promise<SearchResults> =>
      api((c) =>
        c.POST('/search', { body: { q, ...query, limit: SEARCH_PAGE_SIZE, offset: pageParam }, signal }),
      ),
    initialPageParam: 0,
    getNextPageParam: (last) => last.next_offset ?? undefined,
    placeholderData: (previous) => previous,
    enabled,
  })
}

export function useMeeting(id: number | null) {
  return useQuery({
    queryKey: keys.meeting(id ?? -1),
    queryFn: () => api((c) => c.GET('/meetings/{meeting_id}', { params: { path: { meeting_id: id ?? -1 } } })),
    enabled: id != null,
  })
}

export function useSummaries(id: number, enabled: boolean) {
  return useQuery({
    queryKey: keys.summaries(id),
    queryFn: () => api((c) => c.GET('/meetings/{meeting_id}/summaries', { params: { path: { meeting_id: id } } })),
    enabled,
  })
}

/** The tokens and cost of everything engines wrote in a period. */
export function useUsage(period: { since: Date | null; until: Date | null }) {
  const since = period.since && toOffsetIso(period.since)
  const until = period.until && toOffsetIso(period.until)
  return useQuery({
    queryKey: keys.usage(since, until),
    queryFn: () => api((c) => c.GET('/usage', { params: { query: { since, until } } })),
  })
}

export function useMeetingUsage(id: number) {
  return useQuery({
    queryKey: keys.meetingUsage(id),
    queryFn: () => api((c) => c.GET('/meetings/{meeting_id}/usage', { params: { path: { meeting_id: id } } })),
  })
}

export function useSummary(id: number, summaryId: number | null) {
  return useQuery({
    queryKey: keys.summary(id, summaryId ?? -1),
    queryFn: () =>
      api((c) =>
        c.GET('/meetings/{meeting_id}/summaries/{summary_id}', {
          params: { path: { meeting_id: id, summary_id: summaryId ?? -1 } },
        }),
      ),
    enabled: summaryId != null,
  })
}

export function useTranscript(id: number, enabled: boolean) {
  return useQuery({
    queryKey: keys.transcript(id),
    queryFn: () => api((c) => c.GET('/meetings/{meeting_id}/transcript', { params: { path: { meeting_id: id } } })),
    enabled,
  })
}

export function useTags() {
  return useQuery({ queryKey: keys.tags, queryFn: () => api((c) => c.GET('/tags')) })
}

export function useSettings() {
  return useQuery({ queryKey: keys.settings, queryFn: () => api((c) => c.GET('/settings')) })
}

/** The service that can turn speech into text instead of this PC. */
export function useSpeechService() {
  return useQuery({
    queryKey: keys.speechService,
    queryFn: () => api((c) => c.GET('/speech-service')),
    // Until the page no longer says that something is left there.
    refetchInterval: (query) => (query.state.data?.sound_left ? 10_000 : false),
  })
}

/** What follows from a change of the service, its key or its choice. */
export function storeSpeechService(queryClient: QueryClient, service: SpeechService) {
  queryClient.setQueryData(keys.speechService, service)
  void queryClient.invalidateQueries({ queryKey: keys.settings })
}

export function useChooseTranscription() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (transcription: Settings['transcription']) => api((c) => c.PUT('/speech-service', { body: { transcription } })),
    onSuccess: (service) => storeSpeechService(queryClient, service),
    onError: () => void queryClient.invalidateQueries({ queryKey: keys.speechService }),
  })
}

/** A plain request, as for an engine's key: no cache ever holds it. */
export function saveSpeechKey(key: string) {
  return api((c) => c.PUT('/speech-service/key', { body: { key } }))
}

export function removeSpeechKey() {
  return api((c) => c.DELETE('/speech-service/key'))
}

export function useEngines() {
  return useQuery({ queryKey: keys.engines, queryFn: () => api((c) => c.GET('/engines')), staleTime: 15_000 })
}

/** The service gives the list up to about 15 s, and a long one comes in several parts. */
const ENGINE_MODELS_TIMEOUT_MS = 30_000

/** What the engine's service offers. Sends it the stored key, so it is asked only on a person's action. */
export function engineModels(status: EngineStatus) {
  return {
    queryKey: keys.engineModels(status.name, status.base_url ?? ''),
    queryFn: () =>
      api((c) =>
        c.GET('/engines/{name}/models', {
          params: { path: { name: status.name } },
          fetch: timedFetch(ENGINE_MODELS_TIMEOUT_MS),
        }),
      ),
    staleTime: 5 * 60_000,
  }
}

export function useEngineModels(status: EngineStatus, enabled: boolean) {
  return useQuery({ ...engineModels(status), enabled, refetchOnWindowFocus: false, refetchOnReconnect: false })
}

/** The speech model and its download from the setup page, asked each second while that runs. */
export function useSpeechModel(enabled: boolean) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: keys.speechModel,
    queryFn: () => api((c) => c.GET('/speech-model')),
    enabled,
    refetchInterval: ({ state }) => (state.data?.downloading ? 1000 : false),
  })
  const present = query.data?.present
  useEffect(() => {
    // Other places tell from the setup whether the first transcription still has it to download.
    if (present) void queryClient.invalidateQueries({ queryKey: keys.setup })
  }, [present, queryClient])
  return query
}

export function useDownloadSpeechModel() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api((c) => c.POST('/speech-model/download')),
    onSuccess: (status) => queryClient.setQueryData<SpeechModelStatus>(keys.speechModel, status),
  })
}

/** The model that AfterWords runs itself, asked each second while it is downloaded. */
export function useSummaryModel(enabled = true) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: keys.summaryModel,
    queryFn: () => api((c) => c.GET('/summary-model')),
    enabled,
    refetchInterval: ({ state }) => (state.data?.phase ? 1000 : false),
  })
  const known = query.data && `${query.data.present} ${query.data.phase === null}`
  const before = useRef(known)
  useEffect(() => {
    // The engine's own status follows from it: ready, on its way or missing.
    if (known && before.current && known !== before.current) void queryClient.invalidateQueries({ queryKey: keys.engines })
    before.current = known
  }, [known, queryClient])
  return query
}

/** Starts or stops its download, or removes it. */
export function useChangeSummaryModel() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (change: 'download' | 'stop' | 'remove') =>
      api((c) =>
        change === 'download'
          ? c.POST('/summary-model/download')
          : change === 'stop'
            ? c.POST('/summary-model/stop')
            : c.DELETE('/summary-model', { fetch: timedFetch(REMOVE_MODEL_TIMEOUT_MS) }),
      ),
    onSuccess: async (status) => {
      // An answer from before the change must not come after it.
      await queryClient.cancelQueries({ queryKey: keys.summaryModel })
      queryClient.setQueryData<SummaryModelStatus>(keys.summaryModel, status)
      void queryClient.invalidateQueries({ queryKey: keys.engines })
    },
  })
}

export function useSetup() {
  return useQuery({ queryKey: keys.setup, queryFn: () => api((c) => c.GET('/setup')) })
}

export function useDevices() {
  return useQuery({ queryKey: keys.devices, queryFn: () => api((c) => c.GET('/settings/devices')) })
}

export function useWords() {
  return useQuery({ queryKey: keys.words, queryFn: () => api((c) => c.GET('/words')) })
}

export function useSpeakersStatus() {
  return useQuery({ queryKey: keys.speakers, queryFn: () => api((c) => c.GET('/speakers')), staleTime: 15_000 })
}

export function exportText(id: number, format: ExportFormat, parts: readonly FilePart[]) {
  return api((c) =>
    c.GET('/meetings/{meeting_id}/export', { params: { path: { meeting_id: id }, query: { format, parts: [...parts] } } }),
  )
}

/** The meeting as the service renders it, with its length; dropped from the cache once unused. */
export function useExportText(id: number, format: ExportFormat, parts: readonly ExportPart[], enabled: boolean) {
  return useQuery({
    queryKey: keys.exportText(id, format, parts),
    queryFn: () => exportText(id, format, parts),
    enabled,
    gcTime: 0,
    placeholderData: (previous) => previous,
  })
}

export function useExportFolders() {
  return useQuery({ queryKey: keys.exportFolders, queryFn: () => api((c) => c.GET('/export/folders')) })
}

/** This PC's hardware does not change while the app runs. */
export function useSpeechDevices() {
  return useQuery({ queryKey: keys.speechDevices, queryFn: () => api((c) => c.GET('/speech/devices')), staleTime: Infinity })
}

export function useCompareInfo(id: number, enabled: boolean) {
  return useQuery({
    queryKey: keys.compareInfo(id),
    queryFn: () => api((c) => c.GET('/meetings/{meeting_id}/compare-info', { params: { path: { meeting_id: id } } })),
    enabled,
  })
}

export function useComparisons(id: number, enabled: boolean) {
  return useQuery({
    queryKey: keys.comparisons(id),
    queryFn: () => api((c) => c.GET('/meetings/{meeting_id}/comparisons', { params: { path: { meeting_id: id } } })),
    enabled,
  })
}

export function useComparison(id: number, comparisonId: number | null) {
  return useQuery({
    queryKey: keys.comparison(id, comparisonId ?? -1),
    queryFn: () =>
      api((c) =>
        c.GET('/meetings/{meeting_id}/comparisons/{comparison_id}', {
          params: { path: { meeting_id: id, comparison_id: comparisonId ?? -1 } },
        }),
      ),
    enabled: comparisonId != null,
  })
}

export function useActionItems(query: ActionItemsQuery, enabled = true) {
  return useQuery({
    queryKey: keys.actionItems(query),
    queryFn: () => api((c) => c.GET('/action-items', { params: { query } })),
    placeholderData: (previous) => previous,
    enabled,
  })
}

/** Everyone named as a participant, with the meetings they were in. */
export function usePeople() {
  return useQuery({ queryKey: keys.people, queryFn: () => api((c) => c.GET('/people')) })
}

/** How often the backup status is fetched when no backup runs: a scheduled backup can start by itself,
 * and the reminder can become due while the app stays open. */
export const BACKUP_IDLE_POLL_MS = 15 * 60_000

/** The backup folder, a running backup and the last result; polled while a backup runs. */
export function useBackup() {
  return useQuery({
    queryKey: keys.backup,
    queryFn: () => api((c) => c.GET('/backup')),
    refetchInterval: (query) => (query.state.data?.running ? POLL_MS : BACKUP_IDLE_POLL_MS),
  })
}

/** Whether the service works, or could not open the database and only offers a restore. */
export function useHealth() {
  return useQuery({ queryKey: keys.health, queryFn: () => api((c) => c.GET('/health')), staleTime: Infinity })
}

export const RESTORE_POLL_MS = 500

/** What can be restored, from `folder` or from the backup folder when it is empty; polled while a restore runs. */
export function useRestore(folder: string) {
  return useQuery({
    queryKey: keys.restore(folder),
    queryFn: () => api((c) => c.GET('/restore', { params: { query: { folder } } })),
    refetchInterval: (query) => (query.state.data?.running ? RESTORE_POLL_MS : false),
  })
}

/** The saved retention rules and the last run. */
/** The saved rules and the last run; poll while a run asked for from Settings is under way. */
export function useRetention(enabled: boolean, poll = false) {
  return useQuery({
    queryKey: keys.retention,
    queryFn: () => api((c) => c.GET('/retention')),
    enabled,
    refetchInterval: poll ? 1000 : false,
  })
}

/** Runs the saved rules once now, allowing this many deletes; the result shows in useRetention. */
export function useRunRetention() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (allowDeletes: number) => api((c) => c.POST('/retention/run', { body: { allow_deletes: allowDeletes } })),
    onSuccess: (status: RetentionStatus) => queryClient.setQueryData(keys.retention, status),
  })
}

/** How many meetings these days would archive and delete now; null days is that rule off. */
export function useRetentionPreview(archiveDays: number | null, deleteDays: number | null, enabled: boolean) {
  return useQuery({
    queryKey: keys.retentionPreview(archiveDays, deleteDays),
    queryFn: (): Promise<RetentionPreview> =>
      api((c) =>
        c.GET('/retention/preview', {
          params: {
            query: {
              ...(archiveDays != null && { archive_days: archiveDays }),
              ...(deleteDays != null && { delete_days: deleteDays }),
            },
          },
        }),
      ),
    placeholderData: (previous) => previous,
    enabled,
  })
}

export function useTemplates() {
  return useQuery({ queryKey: keys.templates, queryFn: () => api((c) => c.GET('/templates')) })
}

const byName = <T extends { label: string }>([general, ...rest]: T[]): T[] =>
  general ? [general, ...rest.sort((a, b) => a.label.localeCompare(b.label))] : []

/** The meeting types: the summary templates, the general one first, the others by name. */
export function useMeetingTypes() {
  const templates = useTemplates()
  return { ...templates, data: templates.data && byName(templates.data.filter((t) => t.kind === 'summary')) }
}

// Mutations

export function useUpdateMeeting(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (patch: MeetingPatch) =>
      api((c) => c.PATCH('/meetings/{meeting_id}', { params: { path: { meeting_id: id } }, body: patch })),
    onSuccess: (meeting, patch) => {
      queryClient.setQueryData<MeetingDetail>(keys.meeting(id), (old) => (old ? { ...old, meeting } : old))
      void queryClient.invalidateQueries({ queryKey: keys.meetings() })
      // Which meetings of a series come before which.
      if ('started_at' in patch || 'archived' in patch) void queryClient.invalidateQueries({ queryKey: keys.series })
      if ('archived' in patch || 'title' in patch) void queryClient.invalidateQueries({ queryKey: ['search'] })
      if ('archived' in patch) {
        void queryClient.invalidateQueries({ queryKey: keys.actionItems() })
      }
      if ('archived' in patch || 'keep' in patch) void queryClient.invalidateQueries({ queryKey: ['retentionPreview'] })
    },
  })
}

/** What is kept of one meeting, each as [kind, meeting id, ...]. */
const ONE_MEETING = [
  'meeting', 'transcript', 'summaries', 'summary', 'export', 'pictures', 'pictureData', 'compareInfo', 'comparisons',
  'comparison', 'questions',
]

/**
 * Deletes a meeting, then waits until the lists no longer have it. Nothing of it may stay: the service gives the id
 * of a deleted meeting to the next one.
 */
export async function deleteMeeting(queryClient: QueryClient, id: number) {
  try {
    await api((c) => c.DELETE('/meetings/{meeting_id}', { params: { path: { meeting_id: id } } }))
  } catch (error) {
    // Deleted elsewhere already, so the rest is still to be done.
    if (!isGone(error)) throw error
  }
  for (const kind of ONE_MEETING) queryClient.removeQueries({ queryKey: [kind, id] })
  queryClient.removeQueries({ queryKey: keys.earlierMeetings(id) })
  queryClient.removeQueries({ queryKey: keys.meetingUsage(id) })
  queryClient.removeQueries({ queryKey: keys.actionItems({ meeting_id: id }) })
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: keys.meetings() }),
    queryClient.invalidateQueries({ queryKey: ['search'] }),
    queryClient.invalidateQueries({ queryKey: keys.tags }),
  ])
}

/** A meeting without a recording, to hold notes only. */
export function useCreateMeeting() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: NewMeeting) => api((c) => c.POST('/meetings', { body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.meetings() }),
  })
}

export function useImportAudio() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ImportAudio) => api((c) => c.POST('/meetings/import', { body, fetch: timedFetch(IMPORT_TIMEOUT_MS) })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.meetings() }),
  })
}

export function useRetryMeeting(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    /** Here: this meeting is transcribed on this PC, whatever service is chosen for the others. */
    mutationFn: (where: 'here' | undefined) =>
      api((c) =>
        c.POST('/meetings/{meeting_id}/retry', {
          params: { path: { meeting_id: id } },
          ...(where === 'here' && { body: { on_this_pc: true } }),
        }),
      ),
    onSuccess: () => invalidateAfterJob(queryClient, id),
  })
}

export function useStopTranscription(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api((c) => c.POST('/meetings/{meeting_id}/stop-transcription', { params: { path: { meeting_id: id } } })),
    // Also after a refusal: it finished meanwhile, so the page is out of date.
    onSettled: () => invalidateAfterJob(queryClient, id),
  })
}

export function useRedoSummary(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    /** A type becomes the meeting's. */
    mutationFn: (body: { engine: EngineName; type_id?: number }) =>
      api((c) => c.POST('/meetings/{meeting_id}/summaries', { params: { path: { meeting_id: id } }, body })),
    onSuccess: () => invalidateAfterJob(queryClient, id),
  })
}

export async function saveSummary(queryClient: QueryClient, id: number, body: { base_id: number; body_markdown: string }) {
  const summary = await api((c) => c.PUT('/meetings/{meeting_id}/summary', { params: { path: { meeting_id: id } }, body }))
  // Shown at once when the editor closes, before the meeting is fetched again.
  queryClient.setQueryData<MeetingDetail>(keys.meeting(id), (old) => (old ? { ...old, summary } : old))
  invalidateAfterJob(queryClient, id)
  // A rewrite in place does not move the revision.
  void queryClient.invalidateQueries({ queryKey: ['search'] })
  void queryClient.invalidateQueries({ queryKey: ['export'] })
  return summary
}

export function useAddSpeakerLabels(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ withSummary, otherVoices, roomVoices }: { withSummary: boolean; otherVoices: number | null; roomVoices: number | null }) =>
      api((c) =>
        c.POST('/meetings/{meeting_id}/speaker-labels', {
          params: { path: { meeting_id: id } },
          body: { with_summary: withSummary, other_voices: otherVoices, room_voices: roomVoices },
        }),
      ),
    onSuccess: () => invalidateAfterJob(queryClient, id),
  })
}

export function useTranscriptLanguages(id: number, enabled: boolean) {
  return useQuery({
    queryKey: ['transcript-languages', id],
    queryFn: () =>
      api((c) => c.GET('/meetings/{meeting_id}/transcript-languages', { params: { path: { meeting_id: id } } })),
    enabled,
  })
}

/** Whether a backup still has the sound of a meeting that has none any more; '' is the backup folder. */
export function useSoundInBackups(id: number, folder: string, enabled: boolean) {
  return useQuery({
    queryKey: ['sound-in-backups', id, folder],
    queryFn: () =>
      api((c) =>
        c.GET('/meetings/{meeting_id}/sound-in-backups', { params: { path: { meeting_id: id }, query: { folder } } }),
      ),
    enabled,
    // A drive can have been connected, or a backup deleted, since the last look.
    gcTime: 0,
  })
}

export function useTranscribeAgain(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    /** `backupFolder`: where a backup with the sound is, when the meeting has none itself any more. */
    mutationFn: ({ language, backupFolder }: { language: string; backupFolder: string | null }) =>
      api((c) =>
        c.POST('/meetings/{meeting_id}/transcribe-again', {
          params: { path: { meeting_id: id } },
          body: { language, backup_folder: backupFolder },
        }),
      ),
    onSuccess: () => invalidateAfterJob(queryClient, id),
  })
}

export function useRemoveSpeakerLabels(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      api((c) => c.DELETE('/meetings/{meeting_id}/speaker-labels', { params: { path: { meeting_id: id } } })),
    onSuccess: () => {
      invalidateAfterJob(queryClient, id)
      void queryClient.invalidateQueries({ queryKey: keys.transcript(id) })
      void queryClient.invalidateQueries({ queryKey: ['search'] })
    },
  })
}

export function useLogseqStatus() {
  return useQuery({ queryKey: keys.logseq, queryFn: () => api((c) => c.GET('/logseq')) })
}

export function useLogseqToken() {
  const queryClient = useQueryClient()
  return useMutation({
    // The token is the mutation's variables: drop it from the cache as soon as nothing shows it.
    gcTime: 0,
    mutationFn: (token: string | null) =>
      api((c) => (token == null ? c.DELETE('/logseq/token') : c.PUT('/logseq/token', { body: { token } }))),
    onSuccess: (status) => queryClient.setQueryData(keys.logseq, status),
  })
}

/** The next meetings, as the service last read them. It reads the calendar by itself. */
export function useCalendar() {
  return useQuery({
    queryKey: keys.calendar,
    queryFn: () => api((c) => c.GET('/calendar')),
    // Just after the start the service is still reading.
    refetchInterval: ({ state: { data } }) => (data?.connected && !data.read_at && !data.problem ? POLL_MS : CALENDAR_POLL_MS),
  })
}

/** Connects a calendar by its link, or the Outlook on this PC; null disconnects it. */
export function useCalendarLink() {
  const queryClient = useQueryClient()
  return useMutation({
    // As for the Logseq token: the link is a secret, so it leaves the cache at once.
    gcTime: 0,
    mutationFn: (to: { link: string } | 'outlook' | null) =>
      api((c) => {
        if (to == null) return c.DELETE('/calendar/link')
        const fetch = timedFetch(CALENDAR_TIMEOUT_MS)
        return to === 'outlook' ? c.PUT('/calendar/outlook', { fetch }) : c.PUT('/calendar/link', { body: to, fetch })
      }),
    onSuccess: (calendar) => queryClient.setQueryData(keys.calendar, calendar),
    // Disconnecting can fail and still have ended the reading.
    onError: () => queryClient.invalidateQueries({ queryKey: keys.calendar }),
  })
}

export function useReadCalendar() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api((c) => c.POST('/calendar/read', { fetch: timedFetch(CALENDAR_TIMEOUT_MS) })),
    onSuccess: (calendar) => queryClient.setQueryData(keys.calendar, calendar),
  })
}

export function useLogseqGraph() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (name: string) => api((c) => c.PUT('/logseq/graph', { body: { name } })),
    onSuccess: (status) => {
      queryClient.setQueryData(keys.logseq, status)
      // The meeting menu's row follows the chosen graph.
      void queryClient.invalidateQueries({ queryKey: keys.exportFolders })
    },
  })
}

function invalidateAfterJob(queryClient: QueryClient, id: number) {
  void queryClient.invalidateQueries({ queryKey: keys.state })
  void queryClient.invalidateQueries({ queryKey: keys.meeting(id) })
  void queryClient.invalidateQueries({ queryKey: keys.meetings() })
  void queryClient.invalidateQueries({ queryKey: keys.compareInfo(id) })
}

export interface OtherNoteInput {
  author: string
  body_markdown: string
}

export function usePictures(id: number) {
  return useQuery({
    queryKey: keys.pictures(id),
    queryFn: () => api((c) => c.GET('/meetings/{meeting_id}/pictures', { params: { path: { meeting_id: id } } })),
  })
}

/** One picture as a data URL, which the page may show without loading anything from elsewhere. */
export function usePictureUrl(id: number, pictureId: number) {
  return useQuery({
    queryKey: keys.pictureData(id, pictureId),
    queryFn: async () => {
      const picture = await api((c) =>
        c.GET('/meetings/{meeting_id}/pictures/{picture_id}', { params: { path: { meeting_id: id, picture_id: pictureId } } }),
      )
      return `data:${picture.mime};base64,${picture.data_base64}`
    },
    staleTime: Infinity,
  })
}

export function usePictureActions(id: number) {
  const queryClient = useQueryClient()
  const settle = () => queryClient.invalidateQueries({ queryKey: keys.pictures(id) })
  const add = useMutation({
    mutationFn: async (file: Blob) => {
      if (file.size > MAX_PICTURE_BYTES) throw new Error(TOO_LARGE)
      const data_base64 = await toBase64(file)
      return api((c) => c.POST('/meetings/{meeting_id}/pictures', { params: { path: { meeting_id: id } }, body: { data_base64 } }))
    },
    onSuccess: settle,
  })
  const remove = useMutation({
    mutationFn: (pictureId: number) =>
      api((c) =>
        c.DELETE('/meetings/{meeting_id}/pictures/{picture_id}', { params: { path: { meeting_id: id, picture_id: pictureId } } }),
      ),
    onSuccess: async (_, pictureId) => {
      // After the list refresh, so a still-mounted thumbnail does not fetch it again.
      await settle()
      queryClient.removeQueries({ queryKey: keys.pictureData(id, pictureId) })
    },
  })
  return { add, remove }
}

/** Add, change or delete someone else's notes; the meeting and what a comparison could use follow. */
export function useOtherNotes(id: number) {
  const queryClient = useQueryClient()
  const settle = () => {
    void queryClient.invalidateQueries({ queryKey: keys.meeting(id) })
    void queryClient.invalidateQueries({ queryKey: keys.compareInfo(id) })
    void queryClient.invalidateQueries({ queryKey: ['search'] })
    void queryClient.invalidateQueries({ queryKey: ['export'] })
  }
  const path = (noteId: number) => ({ params: { path: { meeting_id: id, note_id: noteId } } })
  const add = useMutation({
    mutationFn: (body: OtherNoteInput) =>
      api((c) => c.POST('/meetings/{meeting_id}/other-notes', { params: { path: { meeting_id: id } }, body })),
    onSuccess: settle,
  })
  const update = useMutation({
    mutationFn: ({ noteId, ...body }: OtherNoteInput & { noteId: number }) =>
      api((c) => c.PATCH('/meetings/{meeting_id}/other-notes/{note_id}', { ...path(noteId), body })),
    onSuccess: settle,
  })
  const remove = useMutation({
    mutationFn: (noteId: number) => api((c) => c.DELETE('/meetings/{meeting_id}/other-notes/{note_id}', path(noteId))),
    onSuccess: settle,
  })
  return { add, update, remove }
}

export function useCompareNotes(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (afterEdit: boolean) =>
      api((c) =>
        c.POST('/meetings/{meeting_id}/comparisons', {
          params: { path: { meeting_id: id } },
          body: { after_edit: afterEdit },
        }),
      ),
    onSuccess: () => invalidateAfterJob(queryClient, id),
  })
}

type ChoiceChange =
  { action: 'set'; index: number; choice: NonNullable<Disagreement['choice']> } | { action: 'accept' } | { action: 'clear' }

/**
 * Choose per disagreement, accept the suggestions or clear them all, shown at once. A failure puts
 * back what was there; the next answer from the service settles the counts and the reasons.
 */
/** `onFailed` hears of every failed save, also one that a later choice has overtaken. */
export function useComparisonChoices(id: number, comparisonId: number, onFailed: (change: ChoiceChange, error: Error) => void) {
  const queryClient = useQueryClient()
  const pending = useRef(0)
  const put = (change: (c: Comparison) => Comparison) => {
    queryClient.setQueryData<MeetingDetail>(keys.meeting(id), (old) =>
      old?.comparison?.id === comparisonId ? { ...old, comparison: change(old.comparison) } : old,
    )
    queryClient.setQueryData<Comparison>(keys.comparison(id, comparisonId), (old) => (old ? change(old) : old))
  }
  const current = () => queryClient.getQueryData<MeetingDetail>(keys.meeting(id))?.comparison
  return useMutation({
    // One at a time, so the service sees and answers the choices in the order they were made.
    scope: { id: `choices-${String(id)}-${String(comparisonId)}` },
    mutationFn: (change: ChoiceChange) => {
      const path = { params: { path: { meeting_id: id, comparison_id: comparisonId } } }
      if (change.action === 'set') {
        return api((c) =>
          c.PUT('/meetings/{meeting_id}/comparisons/{comparison_id}/choices/{index}', {
            params: { path: { meeting_id: id, comparison_id: comparisonId, index: change.index } },
            body: change.choice,
          }),
        )
      }
      if (change.action === 'accept') {
        return api((c) => c.POST('/meetings/{meeting_id}/comparisons/{comparison_id}/choices/accept-suggestions', path))
      }
      return api((c) => c.DELETE('/meetings/{meeting_id}/comparisons/{comparison_id}/choices', path))
    },
    onMutate: async (change) => {
      pending.current += 1
      await queryClient.cancelQueries({ queryKey: keys.meeting(id) })
      const before = current()?.disagreements.map((d) => d.choice) ?? []
      put((c) =>
        withChoices(c, (d) =>
          change.action === 'clear'
            ? null
            : change.action === 'accept'
              ? (d.choice ?? (d.suggested != null ? { kind: 'claim', claim: d.suggested } : null))
              : d.index === change.index
                ? change.choice
                : d.choice,
        ),
      )
      return { before }
    },
    onError: (error, change, context) => {
      onFailed(change, error)
      // Only what this change touched goes back, so a later choice made meanwhile stays.
      put((c) =>
        withChoices(c, (d) => (change.action !== 'set' || d.index === change.index ? (context?.before[d.index] ?? null) : d.choice)),
      )
    },
    onSuccess: (comparison) => {
      // An older answer would undo a choice made after it; the last one carries them all.
      if (pending.current === 1) put(() => comparison)
    },
    onSettled: () => {
      pending.current -= 1
      if (pending.current === 0) void queryClient.invalidateQueries({ queryKey: keys.comparisons(id) })
    },
  })
}

export function useApplyChoices(id: number, comparisonId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      api((c) =>
        c.POST('/meetings/{meeting_id}/comparisons/{comparison_id}/apply-choices', {
          params: { path: { meeting_id: id, comparison_id: comparisonId } },
        }),
      ),
    onSuccess: () => invalidateAfterJob(queryClient, id),
  })
}

export function useQuestions(id: number, enabled: boolean) {
  return useQuery({
    queryKey: keys.questions(id),
    queryFn: () => api((c) => c.GET('/meetings/{meeting_id}/questions', { params: { path: { meeting_id: id } } })),
    enabled,
  })
}

/** Ask, retry or delete a question; the thread shows the change before the next refetch. */
export function useQuestionActions(id: number) {
  const queryClient = useQueryClient()
  const path = (questionId: number) => ({ params: { path: { meeting_id: id, question_id: questionId } } })
  const update = (change: (thread: QuestionThread) => QuestionThread) =>
    queryClient.setQueryData<QuestionThread>(keys.questions(id), (thread) => (thread ? change(thread) : thread))
  const settle = () => {
    invalidateAfterJob(queryClient, id)
    void queryClient.invalidateQueries({ queryKey: keys.questions(id) })
  }
  const ask = useMutation({
    mutationFn: ({ question, engine }: { question: string; engine: EngineName }) =>
      api((c) =>
        c.POST('/meetings/{meeting_id}/questions', { params: { path: { meeting_id: id } }, body: { question, engine } }),
      ),
    onSuccess: ({ question }) => {
      update((t) => ({ ...t, can_ask: false, questions: [...t.questions, question] }))
      settle()
    },
  })
  const retry = useMutation({
    mutationFn: (questionId: number) => api((c) => c.POST('/meetings/{meeting_id}/questions/{question_id}/retry', path(questionId))),
    onSuccess: ({ question }) => {
      update((t) => ({ ...t, can_ask: false, questions: t.questions.map((q) => (q.id === question.id ? question : q)) }))
      settle()
    },
  })
  const remove = useMutation({
    mutationFn: (questionId: number) => api((c) => c.DELETE('/meetings/{meeting_id}/questions/{question_id}', path(questionId))),
    onSuccess: (_, questionId) => {
      update((t) => ({ ...t, questions: t.questions.filter((q) => q.id !== questionId) }))
      settle()
    },
  })
  return { ask, retry, remove }
}

export function saveCombinedDraft(id: number, comparisonId: number, bodyMarkdown: string) {
  return api((c) =>
    c.PUT('/meetings/{meeting_id}/comparisons/{comparison_id}/draft', {
      params: { path: { meeting_id: id, comparison_id: comparisonId } },
      body: { body_markdown: bodyMarkdown },
    }),
  )
}

export function saveNote(id: number, bodyMarkdown: string) {
  return api((c) =>
    c.PUT('/meetings/{meeting_id}/note', {
      params: { path: { meeting_id: id } },
      body: { body_markdown: bodyMarkdown },
    }),
  )
}

export function useMeetingTag(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ tagId, assigned }: { tagId: number; assigned: boolean }) =>
      api((c) => {
        const options = { params: { path: { meeting_id: id, tag_id: tagId } } }
        return assigned ? c.PUT('/meetings/{meeting_id}/tags/{tag_id}', options) : c.DELETE('/meetings/{meeting_id}/tags/{tag_id}', options)
      }),
    onSuccess: (tags) => {
      queryClient.setQueryData<MeetingDetail>(keys.meeting(id), (old) =>
        old ? { ...old, meeting: { ...old.meeting, tags } } : old,
      )
      void queryClient.invalidateQueries({ queryKey: keys.meetings() })
      void queryClient.invalidateQueries({ queryKey: ['search'] })
      void queryClient.invalidateQueries({ queryKey: keys.tags })
    },
  })
}

export function useCreateTag() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: { name: string; color: string | null }) => api((c) => c.POST('/tags', { body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.tags }),
  })
}

export function useUpdateTag() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, name, color }: { id: number; name?: string; color?: string | null }) =>
      api((c) => c.PATCH('/tags/{tag_id}', { params: { path: { tag_id: id } }, body: { name, color } })),
    onSuccess: () => invalidateTagged(queryClient),
  })
}

export function useDeleteTag() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => api((c) => c.DELETE('/tags/{tag_id}', { params: { path: { tag_id: id } } })),
    onSuccess: () => invalidateTagged(queryClient),
  })
}

function invalidateTagged(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: keys.tags })
  void queryClient.invalidateQueries({ queryKey: keys.meetings() })
  void queryClient.invalidateQueries({ queryKey: ['search'] })
  void queryClient.invalidateQueries({ queryKey: ['meeting'] })
}

/** One speaker's lines go back under "others". */
export function useRemoveSpeaker(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (label: string) =>
      api((c) => c.DELETE('/meetings/{meeting_id}/speakers/{label}', { params: { path: { meeting_id: id, label } } })),
    // The names stand in the summary, the action items and every other text of the meeting.
    onSuccess: () => invalidateContent(queryClient),
  })
}

export function useAddSpeaker(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (name: string) =>
      api((c) => c.POST('/meetings/{meeting_id}/speakers', { params: { path: { meeting_id: id } }, body: { name } })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.transcript(id) })
      void queryClient.invalidateQueries({ queryKey: keys.meeting(id) })
      void queryClient.invalidateQueries({ queryKey: keys.people })
    },
  })
}

/** Says that a voice heard on the microphone is the user, who trades lines with it. */
export function useSetOwnSpeaker(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (label: string) =>
      api((c) => c.POST('/meetings/{meeting_id}/speakers/{label}/own', { params: { path: { meeting_id: id, label } } })),
    onSuccess: () => invalidateContent(queryClient),
  })
}

export function useClearOwnSpeaker(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api((c) => c.DELETE('/meetings/{meeting_id}/own-speaker', { params: { path: { meeting_id: id } } })),
    onSuccess: () => invalidateContent(queryClient),
  })
}

/** Fetches a few seconds of the speaker's voice and plays them. */
export function usePlaySpeakerClip(id: number) {
  return useMutation({
    mutationFn: async (label: string) => {
      const clip = await api((c) =>
        c.GET('/meetings/{meeting_id}/speakers/{label}/clip', { params: { path: { meeting_id: id, label } } }),
      )
      await playWav(clip.wav_base64)
    },
  })
}

export function useRenameSpeaker(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    // One at a time, so that a name corrected at once is not overtaken by the first one.
    scope: { id: `speakers-${String(id)}` },
    mutationFn: ({ label, displayName }: { label: string; displayName: string | null }) =>
      api((c) =>
        c.PUT('/meetings/{meeting_id}/speakers/{label}', {
          params: { path: { meeting_id: id, label } },
          body: { display_name: displayName },
        }),
      ),
    // The names stand in the summary, the action items and every other text of the meeting.
    onSuccess: () => invalidateContent(queryClient),
  })
}

/**
 * Gives an invited person's name to the speaker it was pressed for, or adds the person when it was for nobody.
 * It waits for names on their way, and looks at the meeting again: a speaker who has a name by then keeps it.
 * Pending until the page has the new list.
 */
export function useChooseInvited(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    scope: { id: `speakers-${String(id)}` },
    mutationFn: async ({ label, name }: { label: string | null; name: string }) => {
      const path = { meeting_id: id }
      if (label === null) {
        await api((c) => c.POST('/meetings/{meeting_id}/speakers', { params: { path }, body: { name } }))
        return
      }
      const now = await api((c) => c.GET('/meetings/{meeting_id}', { params: { path } }))
      const speaker = now.speakers.find((s) => s.label === label)
      if (!speaker || !needsName(speaker)) return
      await api((c) => c.PUT('/meetings/{meeting_id}/speakers/{label}', { params: { path: { ...path, label } }, body: { display_name: name } }))
    },
    onSuccess: async () => {
      invalidateContent(queryClient)
      // The one that has just begun, not a second one.
      await queryClient.invalidateQueries({ queryKey: keys.meeting(id) }, { cancelRefetch: false })
    },
  })
}

const ENGINE_SETTINGS = ['ollama_url', 'ollama_model', 'default_engine'] as const
const EXPORT_SETTINGS = ['export_dir', 'logseq_graph_dir', 'obsidian_vault_dir'] as const

export function useUpdateSettings() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (patch: SettingsPatch) => api((c) => c.PATCH('/settings', { body: patch })),
    onSuccess: (settings: Settings, patch) => {
      queryClient.setQueryData(keys.settings, settings)
      if (ENGINE_SETTINGS.some((key) => key in patch)) invalidateEngines(queryClient)
      if (EXPORT_SETTINGS.some((key) => key in patch)) void queryClient.invalidateQueries({ queryKey: keys.exportFolders })
      if ('archive_after_days' in patch || 'delete_after_days' in patch) {
        void queryClient.invalidateQueries({ queryKey: keys.retention })
      }
      // The device list itself does not change with a setting, only which device is chosen.
      queryClient.setQueryData<AudioDevices>(keys.devices, (old) =>
        old ? { ...old, mic_device: settings.mic_device, system_device: settings.system_device } : old,
      )
    },
  })
}

function invalidateEngines(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: keys.engines })
  void queryClient.invalidateQueries({ queryKey: keys.setup })
  void queryClient.invalidateQueries({ queryKey: ['compareInfo'] })
}

/** Puts one engine's new status in the list, and refetches what depends on it. */
export function storeEngine(queryClient: QueryClient, status: EngineStatus) {
  queryClient.setQueryData<EngineStatus[]>(keys.engines, (old) => old?.map((e) => (e.name === status.name ? status : e)))
  void queryClient.invalidateQueries({ queryKey: keys.setup })
  void queryClient.invalidateQueries({ queryKey: keys.settings })
  void queryClient.invalidateQueries({ queryKey: ['compareInfo'] })
}

export function useUpdateEngine(name: EngineName) {
  const queryClient = useQueryClient()
  return useMutation({
    // An address can be pasted with more in it than it should hold; it is not kept after the answer.
    gcTime: 0,
    mutationFn: (patch: EnginePatch) => api((c) => c.PATCH('/engines/{name}', { params: { path: { name } }, body: patch })),
    onSuccess: (status) => storeEngine(queryClient, status),
  })
}

export type KeyEngineName = Extract<EngineName, 'claude_api' | 'openai'>

/**
 * Sends a key once. Deliberately not a mutation: TanStack keeps a mutation's variables in its cache,
 * and the key must live only in the input until it is sent. `baseUrl` is the address it was given for,
 * which the Claude engine does not have.
 */
export function saveEngineKey(name: KeyEngineName, key: string, baseUrl: string | undefined) {
  return api((c) => c.PUT('/engines/{name}/key', { params: { path: { name } }, body: { key, base_url: baseUrl } }))
}

export function removeEngineKey(name: KeyEngineName) {
  return api((c) => c.DELETE('/engines/{name}/key', { params: { path: { name } } }))
}

/** The service gives a test up to about 30 s, retries included. */
const ENGINE_TEST_TIMEOUT_MS = 45_000
/** It loads the model on this PC first, and gives that up to 5 minutes. */
const LOCAL_TEST_TIMEOUT_MS = 320_000

export function testEngine(name: EngineName) {
  return api((c) => c.POST('/engines/{name}/test', { params: { path: { name } }, fetch: timedFetch(name === 'local' ? LOCAL_TEST_TIMEOUT_MS : ENGINE_TEST_TIMEOUT_MS) }))
}

export function useCompleteSetup() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (engine: EngineName) => api((c) => c.POST('/setup', { body: { default_engine: engine } })),
    onSuccess: (setup) => {
      queryClient.setQueryData(keys.setup, setup)
      queryClient.setQueryData(keys.engines, setup.engines)
      void queryClient.invalidateQueries({ queryKey: keys.settings })
    },
  })
}

export function useReplaceWords() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (words: string[]) => api((c) => c.PUT('/words', { body: { words } })),
    onSuccess: (list) => queryClient.setQueryData(keys.words, list),
  })
}

export function useUpdateTemplate() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, prompt, name, reset }: { id: number; prompt?: string; name?: string; reset?: boolean }) =>
      api((c) =>
        reset
          ? c.POST('/templates/{template_id}/reset', { params: { path: { template_id: id } } })
          : c.PATCH('/templates/{template_id}', { params: { path: { template_id: id } }, body: { prompt, name } }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.templates }),
  })
}

/** A meeting type of the person's own. */
export function useCreateMeetingType() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: { name: string; prompt: string }) => api((c) => c.POST('/templates', { body })),
    onSuccess: (made) => {
      // Shown at once, so the page can go on to it.
      queryClient.setQueryData<Template[]>(keys.templates, (old) => (old ? [...old, made] : old))
      return queryClient.invalidateQueries({ queryKey: keys.templates })
    },
  })
}

/** Its meetings and series go back to the general type. */
export function useDeleteMeetingType() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => api((c) => c.DELETE('/templates/{template_id}', { params: { path: { template_id: id } } })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.series })
      void queryClient.invalidateQueries({ queryKey: keys.meetings() })
      void queryClient.invalidateQueries({ queryKey: ['meeting'] })
      return queryClient.invalidateQueries({ queryKey: keys.templates })
    },
  })
}

/**
 * Tick, edit, add and delete action items. A tick shows at once in every list that holds the item and
 * is put back if the service refuses it; the other changes show when the service answers.
 */
export function useActionItemActions() {
  const queryClient = useQueryClient()
  const lists = { queryKey: keys.actionItems() }
  const replace = (item: ActionItem) =>
    queryClient.setQueriesData<ActionItem[]>(lists, (old) => old?.map((i) => (i.id === item.id ? item : i)))
  const settle = () => queryClient.invalidateQueries(lists)
  const path = (item: Pick<ActionItem, 'id' | 'meeting_id'>) => ({ params: { path: { meeting_id: item.meeting_id, item_id: item.id } } })

  const tick = useMutation({
    mutationFn: ({ item, done }: { item: ActionItem; done: boolean }) =>
      api((c) => c.PATCH('/meetings/{meeting_id}/action-items/{item_id}', { ...path(item), body: { done } })),
    onMutate: async ({ item, done }) => {
      await queryClient.cancelQueries(lists)
      const before = queryClient.getQueriesData<ActionItem[]>(lists)
      replace({ ...item, done, done_at: done ? new Date().toISOString() : null })
      return { before }
    },
    onError: (_error, _vars, context) => {
      for (const [key, data] of context?.before ?? []) queryClient.setQueryData(key, data)
    },
    onSuccess: replace,
    onSettled: settle,
  })
  const update = useMutation({
    mutationFn: ({ item, patch }: { item: ActionItem; patch: ActionItemPatch }) =>
      api((c) => c.PATCH('/meetings/{meeting_id}/action-items/{item_id}', { ...path(item), body: patch })),
    onSuccess: (item) => {
      replace(item)
      void settle()
    },
  })
  const add = useMutation({
    mutationFn: ({ meetingId, body }: { meetingId: number; body: ActionItemCreate }) =>
      api((c) => c.POST('/meetings/{meeting_id}/action-items', { params: { path: { meeting_id: meetingId } }, body })),
    onSuccess: settle,
  })
  const remove = useMutation({
    mutationFn: (item: ActionItem) => api((c) => c.DELETE('/meetings/{meeting_id}/action-items/{item_id}', path(item))),
    onSuccess: (_, item) => {
      queryClient.setQueriesData<ActionItem[]>(lists, (old) => old?.filter((i) => i.id !== item.id))
      void settle()
    },
  })
  return { tick, update, add, remove }
}

export function useSetBackupFolder() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (folder: string) => api((c) => c.PUT('/backup/folder', { body: { folder } })),
    onSuccess: (status) => queryClient.setQueryData<BackupStatus>(keys.backup, status),
  })
}

export function useSetBackupSchedule() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (everyDays: 0 | 1 | 7) =>
      api((c) => c.PUT('/backup/schedule', { body: { every_days: everyDays } })),
    onSuccess: (status) => queryClient.setQueryData<BackupStatus>(keys.backup, status),
  })
}

/** The answer already says the backup runs, which starts the polling. */
export function useStartBackup() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api((c) => c.POST('/backup')),
    onSuccess: (status) => queryClient.setQueryData<BackupStatus>(keys.backup, status),
  })
}

/** Each answer is the new status; a restore that runs starts the polling. */
function useRestoreChange<V>(folder: string, change: (value: V) => Promise<RestoreStatus>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: change,
    onSuccess: (status) => {
      if (status.running) queryClient.setQueryData<RestoreStatus>(keys.restore(folder), status)
      else void queryClient.invalidateQueries({ queryKey: keys.restores })
    },
  })
}

export const useStartRestore = (folder: string) =>
  useRestoreChange(folder, (id: string) => api((c) => c.POST('/restore', { body: { id, folder } })))

export const useStartEmpty = (folder: string) =>
  useRestoreChange<undefined>(folder, () => api((c) => c.POST('/restore/empty')))

export const useCancelRestore = (folder: string) =>
  useRestoreChange<undefined>(folder, () => api((c) => c.DELETE('/restore')))

export function useRecordingControls() {
  const queryClient = useQueryClient()
  // Waits until the new state is in, so a button is busy for as long as it still shows the old one.
  const settle = () => {
    void queryClient.invalidateQueries({ queryKey: keys.meetings() })
    return queryClient.invalidateQueries({ queryKey: keys.state })
  }
  const start = useMutation({
    // The service takes engine and speaker labels from the settings.
    mutationFn: (how: RecordAs | undefined) => api((c) => c.POST('/recording/start', { body: how ?? {} })),
    // The meeting opens as soon as the recording runs.
    onSuccess: () => void settle(),
  })
  const pause = useMutation({ mutationFn: () => api((c) => c.POST('/recording/pause')), onSuccess: settle })
  const resume = useMutation({ mutationFn: () => api((c) => c.POST('/recording/resume')), onSuccess: settle })
  const stop = useMutation({ mutationFn: () => api((c) => c.POST('/recording/stop')), onSuccess: settle })
  return { start, pause, resume, stop }
}

/** Says no to the question about a meeting in the calendar. */
export function useLeaveMeeting() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (meetingId: string) => api((c) => c.POST('/calendar/meetings/{meeting_id}/not-now', { params: { path: { meeting_id: meetingId } } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.state }),
  })
}

/** A no to the question about a call. The yes is starting or stopping the recording. */
export function useAnswerCall() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ callId, answer }: { callId: number; answer: CallAnswer['answer'] }) =>
      api((c) => c.POST('/calls/{call_id}/answer', { params: { path: { call_id: callId } }, body: { answer } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.state }),
  })
}

interface FileExport {
  parts: readonly FilePart[] | null
  /** Chosen for this file; without it the file goes to the export folder. */
  folder?: string
}

export function useExportFile(id: number) {
  return useMutation({
    mutationFn: ({ parts, folder }: FileExport) =>
      api((c) =>
        c.POST('/meetings/{meeting_id}/export/file', {
          params: { path: { meeting_id: id } },
          body: { parts: parts ? [...parts] : null, folder },
        }),
      ),
  })
}

export function useExportWord(id: number) {
  return useMutation({
    mutationFn: ({ parts, folder }: FileExport) =>
      api((c) =>
        c.POST('/meetings/{meeting_id}/export/word', {
          params: { path: { meeting_id: id } },
          body: { parts: parts ? [...parts] : null, folder },
        }),
      ),
  })
}

export function useExportObsidian(id: number) {
  return useMutation({
    mutationFn: (parts: readonly FilePart[] | null) =>
      api((c) =>
        c.POST('/meetings/{meeting_id}/export/obsidian', {
          params: { path: { meeting_id: id } },
          body: { parts: parts ? [...parts] : null },
        }),
      ),
  })
}

export function useExportLogseq(id: number) {
  return useMutation({
    mutationFn: (parts: readonly ExportPart[] | null) =>
      api((c) =>
        c.POST('/meetings/{meeting_id}/export/logseq', {
          params: { path: { meeting_id: id } },
          body: { parts: parts ? [...parts] : null },
        }),
      ),
  })
}

export function useExportLogseqDb(id: number) {
  return useMutation({
    mutationFn: (parts: readonly ExportPart[] | null) =>
      api((c) =>
        c.POST('/meetings/{meeting_id}/export/logseq-db', {
          params: { path: { meeting_id: id } },
          body: { parts: parts ? [...parts] : null },
        }),
      ),
  })
}

/** A batch writes one file after another, so it may take far longer than other requests. */
export const BATCH_TIMEOUT_MS = 15 * 60_000

export function useBatchExport() {
  return useMutation({
    mutationFn: (body: BatchExportRequest) =>
      api((c) => c.POST('/export/batch', { body, fetch: timedFetch(BATCH_TIMEOUT_MS) })),
  })
}

// Decision log

export function useSeries() {
  return useQuery({ queryKey: keys.series, queryFn: () => api((c) => c.GET('/series')) })
}

export function useRenameSeries() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, name }: { id: number; name: string }) =>
      api((c) => c.PATCH('/series/{series_id}', { params: { path: { series_id: id } }, body: { name } })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['search'] })
      return queryClient.invalidateQueries({ queryKey: keys.series })
    },
  })
}

/** Its meetings stay, without a series; its decision log goes. */
export function useDeleteSeries() {
  const queryClient = useQueryClient()
  return useMutation({
    /** Without with_decisions, the service refuses when the log got decisions the person was not told about. */
    mutationFn: ({ id, with_decisions }: { id: number; with_decisions: boolean }) =>
      api((c) => c.DELETE('/series/{series_id}', { params: { path: { series_id: id }, query: { with_decisions } } })),
    onError: () => queryClient.invalidateQueries({ queryKey: keys.series }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.series })
      void queryClient.invalidateQueries({ queryKey: keys.meetings() })
      void queryClient.invalidateQueries({ queryKey: ['search'] })
      // Its meetings, and what their Decisions tabs say about the log.
      void queryClient.invalidateQueries({ queryKey: ['meeting'] })
    },
  })
}

export function useSeriesDecisions(seriesId: number | null) {
  return useQuery({
    queryKey: keys.seriesDecisions(seriesId ?? -1),
    queryFn: () => api((c) => c.GET('/series/{series_id}/decisions', { params: { path: { series_id: seriesId ?? -1 } } })),
    enabled: seriesId != null,
  })
}

/** The meetings with found decisions nobody has answered yet, newest first. */
export function usePendingDecisions() {
  return useQuery({ queryKey: keys.pendingDecisions, queryFn: () => api((c) => c.GET('/decisions/pending')) })
}

/** The meetings held before this one in its series, newest first. */
export function useEarlierMeetings(meetingId: number) {
  return useQuery({
    queryKey: keys.earlierMeetings(meetingId),
    queryFn: () => api((c) => c.GET('/meetings/{meeting_id}/earlier', { params: { path: { meeting_id: meetingId } } })),
  })
}

/** Adds a decision no meeting stands behind to the log of a series. */
export function useRecordDecisionByHand(seriesId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: RecordDecisionByHand) =>
      api((c) => c.POST('/series/{series_id}/decisions', { params: { path: { series_id: seriesId } }, body })),
    onSuccess: (decisions) => {
      queryClient.setQueryData(keys.seriesDecisions(seriesId), decisions)
      void queryClient.invalidateQueries({ queryKey: keys.series })
    },
  })
}

/** Corrects or removes one line of a log, from the log's own page. */
export function useLogVersionActions() {
  const queryClient = useQueryClient()
  const settle = (_: unknown, to: { meetingId: number | null }) => {
    if (to.meetingId != null) void queryClient.invalidateQueries({ queryKey: keys.meetingDecisions(to.meetingId) })
    return queryClient.invalidateQueries({ queryKey: keys.series })
  }
  const setKind = useMutation({
    mutationFn: (to: { id: number; meetingId: number | null; kind: DecisionKind }) =>
      api((c) => c.PATCH('/decisions/versions/{version_id}', { params: { path: { version_id: to.id } }, body: { kind: to.kind } })),
    onSuccess: settle,
  })
  const setText = useMutation({
    mutationFn: (to: { id: number; meetingId: number | null; text: string }) =>
      api((c) => c.PATCH('/decisions/versions/{version_id}', { params: { path: { version_id: to.id } }, body: { text: to.text } })),
    onSuccess: settle,
  })
  const remove = useMutation({
    mutationFn: (to: { id: number; meetingId: number | null }) =>
      api((c) => c.DELETE('/decisions/versions/{version_id}', { params: { path: { version_id: to.id } } })),
    onSuccess: settle,
  })
  const removeDecision = useMutation({
    mutationFn: (decisionId: number) =>
      api((c) => c.DELETE('/decisions/{decision_id}', { params: { path: { decision_id: decisionId } } })),
    // Any meeting may have fed it, so every meeting's found lines are asked for again.
    onSuccess: () => Promise.all([queryClient.invalidateQueries({ queryKey: keys.series }), queryClient.invalidateQueries({ queryKey: ['meeting'] })]),
  })
  return { setKind, setText, remove, removeDecision }
}

export function useMeetingDecisions(meetingId: number) {
  return useQuery({
    queryKey: keys.meetingDecisions(meetingId),
    queryFn: () => api((c) => c.GET('/meetings/{meeting_id}/decisions', { params: { path: { meeting_id: meetingId } } })),
  })
}

export function useExportDecisionLog(seriesId: number) {
  return useMutation({
    mutationFn: (to: { format: 'markdown' | 'word'; showPeople: boolean; folder?: string }) =>
      api((c) =>
        c.POST('/series/{series_id}/export', {
          params: { path: { series_id: seriesId } },
          body: { format: to.format, show_people: to.showPeople, folder: to.folder },
        }),
      ),
  })
}

/** The log as text for the print dialog. */
export function useDecisionLogText(seriesId: number) {
  return useMutation({
    mutationFn: (showPeople: boolean) =>
      api((c) =>
        c.GET('/series/{series_id}/export', { params: { path: { series_id: seriesId }, query: { show_people: showPeople } } }),
      ),
  })
}

/** Puts the meeting in a series; a name makes the series first. */
export function useSetMeetingSeries(meetingId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (to: { id: number | null } | { name: string; type_id: number | null }) => {
      const id = 'name' in to ? (await api((c) => c.POST('/series', { body: { name: to.name, type_id: to.type_id } }))).id : to.id
      return api((c) =>
        c.PUT('/meetings/{meeting_id}/series', { params: { path: { meeting_id: meetingId } }, body: { series_id: id } }),
      )
    },
    onSuccess: (meeting) => {
      queryClient.setQueryData<MeetingDetail>(keys.meeting(meetingId), (old) => (old ? { ...old, meeting } : old))
      void queryClient.invalidateQueries({ queryKey: keys.series })
      void queryClient.invalidateQueries({ queryKey: keys.meetingDecisions(meetingId) })
      void queryClient.invalidateQueries({ queryKey: keys.meetings() })
      void queryClient.invalidateQueries({ queryKey: ['search'] })
    },
  })
}

/** For its coming meetings; the ones with a summary keep their type. */
export function useSetSeriesType() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (to: { id: number; type_id: number }) =>
      api((c) => c.PUT('/series/{series_id}/type', { params: { path: { series_id: to.id } }, body: { type_id: to.type_id } })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.series })
      // Its meetings without a summary follow it.
      void queryClient.invalidateQueries({ queryKey: keys.meetings() })
      void queryClient.invalidateQueries({ queryKey: ['meeting'] })
    },
  })
}

export function useStandupLog() {
  return useQuery({ queryKey: keys.standupLog, queryFn: () => api((c) => c.GET('/standups')) })
}

export function useMeetingStandup(meetingId: number, enabled = true) {
  return useQuery({
    queryKey: keys.meetingStandup(meetingId),
    queryFn: () => api((c) => c.GET('/meetings/{meeting_id}/standup', { params: { path: { meeting_id: meetingId } } })),
    enabled,
  })
}

export function useLogMeetingStandup(meetingId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (updates: StandupUpdate[]) =>
      api((c) => c.PUT('/meetings/{meeting_id}/standup', { params: { path: { meeting_id: meetingId } }, body: { updates } })),
    onSuccess: (standup) => {
      queryClient.setQueryData(keys.meetingStandup(meetingId), standup)
      void queryClient.invalidateQueries({ queryKey: keys.standupLog })
    },
  })
}

export function useDecisionActions(meetingId: number) {
  const queryClient = useQueryClient()
  const path = { params: { path: { meeting_id: meetingId } } }
  const settle = () => {
    void queryClient.invalidateQueries({ queryKey: keys.series })
    return queryClient.invalidateQueries({ queryKey: keys.meetingDecisions(meetingId) })
  }
  const record = useMutation({
    mutationFn: (body: RecordDecision) => api((c) => c.POST('/meetings/{meeting_id}/decisions', { ...path, body })),
    onSuccess: settle,
  })
  const setAside = useMutation({
    mutationFn: (body: SetAsideDecision) => api((c) => c.PUT('/meetings/{meeting_id}/decisions/found', { ...path, body })),
    onSuccess: settle,
  })
  const remove = useMutation({
    mutationFn: (versionId: number) =>
      api((c) => c.DELETE('/decisions/versions/{version_id}', { params: { path: { version_id: versionId } } })),
    onSuccess: settle,
  })
  return { record, setAside, remove }
}

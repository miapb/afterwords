// Invented sample data for the mock mode and the tests. Times are relative to "now" so the list
// always has a Today and a Yesterday.
import type {
  Sleep,
  ActionItem,
  AudioDevices,
  BackupFailure,
  Calendar,
  CallQuestion,
  Comparison,
  Decision,
  Disagreement,
  EngineModel,
  EngineName,
  EngineStatus,
  Job,
  LastBackup,
  LastRestore,
  RestoreFailure,
  RestoreItem,
  RestoreStatus,
  LineRange,
  NoteSource,
  OtherNote,
  PurposeUsage,
  Question,
  Segment,
  RetentionRun,
  Settings,
  Space,
  SpaceInfo,
  Speaker,
  StandupUpdate,
  Summary,
  Template,
  WhereSaid,
} from '../api/types'

export type Scenario =
  | 'default'
  | 'recording'
  | 'call'
  | 'call-over'
  | 'call-calendar'
  | 'room-meeting'
  | 'calendar'
  | 'said'
  | 'outlook'
  | 'nosignal'
  | 'lowdisk'
  | 'empty'
  | 'nomic'
  | 'firstrun'
  | 'localgeneral'
  | 'oldmodel'
  | 'nobackup'
  | 'backuprunning'
  | 'backupfailed'
  | 'backupold'
  | 'restored'
  | 'damaged'
  | 'nocopies'
  | 'newpc'
  | 'retention'
  | 'standup'
  | 'series'
  | 'manyseries'

/** As the service: merge, summarize and compare are one call with nothing to measure. */
export const measuredStep = (step: string) => step === 'transcribe' || step === 'label' || step === 'cleanup'

/** The default speech model's size, as the service gives it, and how long the mock takes to fetch it. */
export const SPEECH_MODEL_BYTES = 828_096_445
export const SPEECH_DOWNLOAD_MS = 40_000

export interface MockTag {
  id: number
  name: string
  color: string | null
}

export const STANDUP_TYPE_ID = 11
/** The built-in meeting types besides General. */
const MOCK_TYPES: [number, string][] = [
  [STANDUP_TYPE_ID, 'Standup'],
  [12, '1-1'],
  [13, 'Retro'],
  [14, 'Project status'],
  [15, 'Customer meeting'],
]
export const typePrompt = (label: string) => `${DEFAULT_SUMMARY_PROMPT}\n\nThis was a meeting of the type: ${label}.`

export interface MockMeeting {
  id: number
  title: string
  started_at: string
  ended_at: string | null
  duration_ms: number | null
  language: string | null
  /** Its summary was asked for in another language. */
  other_language?: boolean
  /** A part of the recording seems to be in it. */
  second_language?: string | null
  /** When the PC slept during the recording. */
  sleeps?: Sleep[]
  space: Space
  status: 'recording' | 'queued' | 'processing' | 'done' | 'failed'
  /** False for a meeting made without a recording, for notes only. */
  recorded: boolean
  engine: EngineName
  label_speakers: boolean
  labels_state: 'done' | 'skipped' | 'failed' | null
  labels_reason: string | null
  other_voices?: number | null
  room_voices?: number | null
  has_audio: boolean
  audio_delete_after?: string | null
  audio_deleted_at?: string | null
  tagIds: number[]
  series_id?: number | null
  type_id?: number | null
  note: string
  otherNotes: OtherNote[]
  pictures?: { id: number; mime: string; data_base64: string; size_bytes: number; created_at: string }[]
  speakers: Speaker[]
  /** Names from the invitation in the calendar. */
  invited?: string[]
  /** Labels made one with someone else, and the label of that one. */
  aliases?: Record<string, string>
  segments: Segment[]
  archived_at?: string | null
  /** Set when un-archived by hand: the archive rule leaves it alone. */
  unarchived_at?: string | null
  // When the row was made; the rules for old meetings count from the later of this and started_at.
  created_at?: string | null
  keep?: boolean
}

/** An action item as stored; the meeting's title, start and space are joined in when it is sent. */
export type MockActionItem = Omit<ActionItem, 'owners' | 'meeting_title' | 'meeting_started_at' | 'meeting_space' | 'meeting_language'>

export type MockSpace = Pick<SpaceInfo, 'key' | 'name' | 'export_dir'>

/** One answer of an engine. cost null: the price is not known. */
export interface MockUse {
  at: Date
  meetingId: number | null
  summaryId: number | null
  run: string
  purpose: PurposeUsage['purpose']
  engine: EngineName
  engineName: string
  model: string
  input: number
  output: number
  cost: number | null
  basis: 'list' | 'reported' | 'local' | 'unknown'
}

export interface MockDb {
  revision: number
  meetings: MockMeeting[]
  tags: MockTag[]
  /** In the order they were added. */
  spaces: MockSpace[]
  summaries: Summary[]
  /** What engines' answers used, oldest first. */
  usage: MockUse[]
  /** Every comparison version, oldest first. */
  comparisons: Comparison[]
  /** Questions about meetings, oldest first. */
  questions: Question[]
  jobs: Job[]
  /** When a job started running, for the moving progress in mock mode. */
  jobStarted: Map<number, number>
  settings: Settings
  engines: MockEngines
  /** Whether the built-in speaker model was downloaded already. */
  speakerModelsPresent: boolean
  /** Whether the speech model was downloaded already; a new install and a new PC have it not. */
  speechModelPresent: boolean
  /** When the download asked for on the setup page began. */
  speechDownloadStarted: number | null
  /** Why the next such download fails. */
  speechDownloadError: string | null
  words: string[]
  templates: Template[]
  devices: AudioDevices
  /** Whether a call was noticed that nobody was asked about yet. */
  callQuestion: CallQuestion | null
  /** The connected calendar; null without one. */
  calendar: Calendar | null
  recording: {
    meetingId: number
    /** `stopped` with a saveProblem: Stop was pressed on a full disk. */
    state: 'recording' | 'paused' | 'stopped'
    startedAt: number
    pausedMs: number
    pausedAt: number | null
    /** For trying a computer-audio track that stays silent. */
    systemSilent?: boolean
    /** A microphone that is open but gives no sound, such as one muted on the headset. */
    micSilent?: boolean
    saveProblem?: 'disk_full' | 'other'
    /** For trying a PC that does not keep up. */
    liveEnded?: boolean
    /** For trying a PC that is too slow for the newest words. */
    liveSlow?: boolean
    /** About how many minutes fitted at the start, on an almost full disk. */
    lowSpaceMin?: number
  } | null
  nextId: number
  /** Files the mock export wrote, by meeting and target, so a re-export says it replaced one. */
  exported: Map<string, string>
  /** The parts the last text, file or Word export asked for. */
  exportedParts: string[] | null
  series: MockSeries[]
  /** What the engine found in a standup meeting, by meeting id. */
  standupFound: Map<number, StandupUpdate[]>
  standupLogged: (StandupUpdate & { id: number; meeting_id: number; said_on: string })[]
  decisions: Decision[]
  /** What was said about a found decision line, by `${meetingId}:${key}`. */
  decisionOutcomes: Map<string, { outcome: 'recorded' | 'same' | 'ignored'; versionId: number | null }>
  /** Where a found decision was said, by `${meetingId}:${text}`. */
  decisionsSaid: Map<string, WhereSaid>
  /** Labels of the speakers a clip was asked for, in order. */
  clipsPlayed: string[]
  /** For trying a failed export: the service's answer to every write. */
  exportFailure: { status: number; detail: string } | null
  /** The chosen Logseq database graph, and the graph open in Logseq. */
  logseqDb: { chosen: string; open: string; token: boolean; running: boolean }
  /** What the hardware check finds; empty when the PC's devices cannot be listed. */
  speechDevices: { id: string; name: string; kind: 'cpu' | 'integrated' | 'discrete' | 'other' }[]
  /** For trying a failed comparison: the reason the next compare job fails with. */
  compareFailure: string | null
  /** For trying a choice that is not saved: the service's answer to every choice change. */
  choicesFailure: { status: number; detail: string; times?: number } | null
  /** For trying the view against a service from before choices. */
  beforeChoices: boolean
  /** For trying the interface against a service from before archive and keep. */
  noRetention: boolean
  retentionRuns: RetentionRun[]
  /** Per comparison, the choices its combined summary was written with (as the service keeps them). */
  appliedChoices: Map<number, string>
  backup: MockBackup
  restore: MockRestore
  actionItems: MockActionItem[]
}

export const NO_CALENDAR: Calendar = { connected: false, host: null, outlook: false, outlook_here: false, names_left_out: false, problem: null, read_at: null, meetings: [] }

/** Read at `now`: one meeting that is on and some later ones. */
export function mockCalendar(now: Date): Calendar {
  const at = (days: number, hours: number, minutes = 0) => new Date(now.getFullYear(), now.getMonth(), now.getDate() + days, hours, minutes)
  const meeting = (id: string, title: string, start: Date, minutes: number) => ({
    id,
    title,
    start: start.toISOString(),
    end: new Date(start.getTime() + minutes * 60_000).toISOString(),
  })
  return {
    connected: true,
    host: 'calendar.google.com',
    outlook: false,
    outlook_here: false,
    names_left_out: false,
    problem: null,
    read_at: now.toISOString(),
    meetings: [
      meeting('kickoff', 'Project kick-off with the harbour team', new Date(now.getTime() - 60_000), 60),
      meeting('sync', 'Weekly sync', at(1, 9), 30),
      meeting('budget', 'Budget review', at(1, 14, 30), 60),
      meeting('design', 'Design review of the new booking page', at(2, 10), 45),
    ],
  }
}

export interface MockRestore {
  /** Why the mock service cannot open its database; null when it works. */
  reason: RestoreStatus['reason']
  items: RestoreItem[]
  running: { startedAt: number; bytesTotal: number } | null
  runMs: number
  last: LastRestore | null
  lastFailure: RestoreFailure | null
  /** For trying a restore that fails: the sentence the next one fails with. */
  failNext: string | null
  /** The database was found damaged while the service runs. */
  damaged: boolean
}

export interface MockBackup {
  folder: string
  last: LastBackup | null
  lastFailure: BackupFailure | null
  running: { startedAt: number; bytesTotal: number; filesTotal: number } | null
  /** How long a mock backup takes. */
  runMs: number
  automaticCount: number
  /** For trying a failed backup: the sentence the next run fails with. */
  failNext: string | null
  everyDays: 0 | 1 | 7
  /** The meetings whose sound the last backup has, for those that have none themselves any more. */
  sound: number[]
}

const MIN = 60_000
const HOUR = 60 * MIN

function at(daysAgo: number, hour: number, minute: number, now: Date): Date {
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() - daysAgo, hour, minute)
}

const iso = (d: Date) => d.toISOString().replace(/\.\d{3}Z$/, 'Z')

const TAGS: MockTag[] = [
  { id: 1, name: 'Team', color: '#2f6fb0' },
  { id: 2, name: 'Planning', color: '#7a4fb5' },
  { id: 3, name: 'Design', color: '#c2417a' },
  { id: 4, name: 'Vendor', color: '#b26a00' },
  { id: 5, name: 'Architecture', color: '#2e7d4f' },
  { id: 6, name: 'Drift', color: '#c0392b' },
  { id: 7, name: 'Customer', color: '#127c88' },
  { id: 8, name: 'Hiring', color: null },
  { id: 9, name: 'Follow-up', color: '#5f6b7a' },
]

const SUMMARY_SYNC = `## Summary

The team went through what is left before the March release. Two items are at risk: the export dialog and the migration of old notes. The group agreed to cut the export dialog from this release and to move the migration to the first week.

## Decisions

- The export dialog moves to the next release.
- The note migration runs in week 1, before any new features.

## Action items

- Write the migration checklist - me - Thursday
- Ask the support team which exports customers use most - Speaker 1 - not stated
- Update the release page with the new scope - Speaker 2 - Friday

## Open questions

- Do we need a dry run of the migration on a copy of production?

## Topics

**Release scope.** The release has eleven items left. Nine are on track. The export dialog needs design work that has not started, so it moves.

**Migration.** Old notes use the previous format. A script exists but has only run on test data. See the [migration notes](https://example.com/migration) for the plan.
`

const SUMMARY_DESIGN = `## Summary

The review covered the three-column layout. The list should stay calm: one line for the title, one for time and tags. Status gets its own line only while a meeting is processing or has failed.

## Decisions

- Recording is shown as a full-width bar that cannot be hidden.
- Tags use a small color dot and the name, never a filled chip.

## Action items

- Try the list at 1024 pixels wide - me - not stated
- Write empty-state text for a new install - Speaker 1 - next week

| Part | Status |
| --- | --- |
| Sidebar | Agreed |
| Meeting list | Needs a second pass |
| Recording bar | Agreed |
`

const SUMMARY_NO_V1 = `## Sammendrag

Møtet handlet om datamodellen for tagger. Vi ble enige om én tabell for tagger og én koblingstabell.

## Beslutninger

- Fargen er valgfri og lagres som heksadesimal.
`

const SUMMARY_NO_V2 = `## Sammendrag

Møtet handlet om datamodellen for tagger og hvordan de filtreres i listen. Vi ble enige om én tabell for tagger med navn og farge, og én koblingstabell mot møter. Filtrering skjer i tjenesten, ikke i grensesnittet.

## Beslutninger

- Fargen er valgfri og lagres som heksadesimal.
- Et navn kan bare brukes én gang.

## Oppgaver

- Skrive migreringen - meg - fredag
- Sjekke at æ, ø og å sorteres riktig - Speaker 1 - ikke oppgitt

## Åpne spørsmål

- Skal en slettet tagg kunne gjenopprettes?
`

const SUMMARY_BUDGET = `## Summary

A short follow-up on the travel budget. The numbers for the spring are approved; the autumn is open until the next quarter.
`

function segments(lines: [string, string, number][]): Segment[] {
  let t = 4_000
  return lines.map(([speaker, text, seconds]) => {
    const start = t
    t += seconds * 1000
    return {
      id: 0,
      start_ms: start,
      end_ms: t - 400,
      text,
      track: speaker === 'me' ? 'mic' : 'system',
      speaker,
    }
  })
}

const SYNC_SEGMENTS = segments([
  ['me', 'Okay, let us start. The main thing today is what is left before the release.', 6],
  ['Speaker 1', 'I counted eleven items on the board. Nine of them look fine.', 5],
  ['Speaker 2', 'The export dialog is one of the two that worry me. Design has not started on it.', 7],
  ['me', 'Then I would rather move it than rush it. Does anyone disagree?', 5],
  ['Speaker 1', 'No, that makes sense. Customers mostly copy the summary anyway.', 6],
  ['Speaker 2', 'I can ask support which exports people actually use.', 4],
  ['me', 'Good. The other one is the migration of old notes.', 4],
  ['Speaker 1', 'The script works on test data. It has never seen production.', 5],
  ['Speaker 2', 'Should we do a dry run on a copy first? I am not sure we have time.', 6],
  ['me', 'Let us keep that as an open question and run the migration in week one.', 6],
  ['Speaker 1', 'Fine by me. I will update the release page by Friday.', 5],
  ['me', 'I will write the migration checklist by Thursday. Thanks, everyone.', 5],
])

const DESIGN_SEGMENTS = segments([
  ['me', 'I have put the three columns side by side. Sidebar, list, meeting.', 6],
  ['Speaker 1', 'The list feels busy. Can the tags go on the same line as the time?', 6],
  ['me', 'Yes, and status only gets a line while something is happening.', 5],
  ['Speaker 1', 'What happens to the recording bar when the window is narrow?', 5],
  ['me', 'It stays. It is the one thing that can never be hidden.', 4],
])

const NO_SEGMENTS = segments([
  ['me', 'Da starter vi. Det gjelder datamodellen for tagger.', 5],
  ['others', 'Jeg foreslår én tabell for tagger og én koblingstabell mot møtene.', 6],
  ['me', 'Enig. Skal fargen være påkrevd?', 3],
  ['others', 'Nei, valgfri. Lagre den som heksadesimal, så er det enkelt å vise.', 6],
  ['me', 'Og vi må sjekke at æ, ø og å sorteres riktig.', 4],
])

const ROLLOUT_SEGMENTS = segments([
  ['me', 'The rollout plan is on the screen. Pilot first, then the rest of the regions.', 6],
  ['others', 'Which region goes first? I wrote down the north.', 4],
  ['me', 'The east goes first. The north has the system change in the same month.', 6],
  ['others', 'Right, east first then. And the pilot runs four weeks?', 4],
  ['me', 'Four weeks. The training is done before the pilot starts.', 5],
  ['others', 'Okay. Who sends the plan to the board?', 3],
  ['me', 'I will, after we agree on the budget line on Monday.', 4],
])

const ROLLOUT_NOTE = `- Pilot in the east first, north later because of the system change
- Pilot runs six weeks, training included
- I send the plan to the board after Monday
`

const ROLLOUT_OTHER = `Rollout plan

- Pilot starts in the north
- Pilot runs four weeks
- Board gets the plan next week
- Budget line still open, decide Monday
`

const SUMMARY_ROLLOUT = `## Summary

The group agreed the order of the rollout. The pilot runs in the east first and takes four weeks; the training comes before it. The plan goes to the board once the budget line is agreed on Monday.
`

const WORKSHOP_NOTE = `- Goal for the quarter: fewer manual steps in the monthly report
- Three ideas on the board, pick one by Friday
- I own the cost estimate
`

const WORKSHOP_OTHER_A = `Workshop notes

- Goal: cut the manual steps in the monthly report
- Ideas: a shared template, a script for the totals, a checklist
- Decision by Friday
- Cost estimate: owner not clear
`

const WORKSHOP_OTHER_B = `- Monthly report takes two days by hand
- Favourite idea: the script for the totals
- Decision next Wednesday
`

const KICKOFF_NOTE = `- Sprint starts Monday the 12th, two weeks
- Interviews first, five users
- I book the rooms
`

const KICKOFF_OTHER_A = `- Start Wednesday the 14th
- Interview eight users, two per segment
- Test the prototype on tablets too
- Incentive budget approved
`

const KICKOFF_OTHER_B = `- Kickoff Monday afternoon, sprint is two weeks
- User interviews first, five or six
- Check-in every Thursday
`

const source = (label: string, author: string, noteId: number | null): NoteSource => ({
  label,
  mine: noteId == null,
  note_id: noteId,
  author,
})

/** The choice fields of a stored run: none chosen yet, and the claim the transcript supports. */
function withChoiceFields(
  base: Omit<Comparison, 'disagreements' | 'open_choices' | 'suggested_open' | 'apply_choices_reason'> & {
    disagreements: Omit<Disagreement, 'index' | 'choice' | 'suggested'>[]
  },
): Comparison {
  const disagreements = base.disagreements.map((d, index) => {
    const supported = d.transcript.status === 'supports' ? d.claims.filter((c) => c.source.label === d.transcript.supports?.label) : []
    const suggested = supported.length === 1 && supported[0] ? d.claims.indexOf(supported[0]) : null
    return { ...d, index, choice: null, suggested }
  })
  return {
    ...base,
    disagreements,
    open_choices: disagreements.length,
    suggested_open: disagreements.filter((d) => d.suggested != null).length,
    apply_choices_reason: 'choose an answer for a disagreement first',
  }
}

/** Two invented runs for the rollout meeting: an earlier one, and the latest with disagreements. */
function addRolloutComparisons(db: MockDb, meeting: MockMeeting, first: Date, second: Date) {
  const me = source('N1', 'Me', null)
  const other = meeting.otherNotes[0]
  const them = source('N2', other?.author ?? 'Colleague A', other?.id ?? null)
  const line = (index: number) => {
    const segment = meeting.segments[index]
    return segment
      ? [{ segment_id: segment.id, start_ms: segment.start_ms, speaker: segment.speaker, text: segment.text }]
      : []
  }
  const base = {
    meeting_id: meeting.id,
    job_id: null,
    engine: 'claude_api',
    model: 'claude-sonnet',
    template_id: 3,
    edited: false,
    edited_at: null,
    transcript_used: true,
    notes_changed: false,
    sources: [me, them],
  }
  const draft = `## Rollout plan

- The pilot starts in the east; the north follows after its system change.
- The pilot runs six weeks, training included.
- The budget line is decided on Monday.
- The plan goes to the board after that.
`
  const latest = `## Rollout plan

- The pilot runs (to confirm: six weeks, training included, or four weeks).
- The pilot starts in (to confirm: the east, with the north after its system change, or the north).
- The budget line is decided on Monday.
- The board gets the plan (to confirm: after the budget line is agreed on Monday, or next week).
`
  db.comparisons.push(
    withChoiceFields({
        ...base,
        id: 1,
        created_at: iso(first),
        shared: [{ text: 'The budget line is decided on Monday.', sources: [me, them] }],
        only_in_one: [],
        disagreements: [],
        body_markdown: draft,
        generated_markdown: draft,
    }),
    withChoiceFields({
        ...base,
        id: 2,
        created_at: iso(second),
        shared: [
          { text: 'There is a pilot before the rest of the regions.', sources: [me, them] },
          { text: 'The budget line is decided on Monday.', sources: [me, them] },
        ],
        only_in_one: [
          { text: 'The training is part of the pilot.', source: me },
          { text: 'The board gets the plan next week.', source: them },
        ],
        disagreements: [
          {
            topic: 'How long the pilot runs',
            claims: [
              { source: me, text: 'Six weeks, training included.' },
              { source: them, text: 'Four weeks.' },
            ],
            transcript: {
              status: 'supports',
              supports: them,
              lines: [...line(3), ...line(4)],
              comment: 'Four weeks is confirmed; the training comes before the pilot.',
            },
          },
          {
            topic: 'Where the pilot starts',
            claims: [
              { source: me, text: 'In the east; the north waits for its system change.' },
              { source: them, text: 'In the north.' },
            ],
            transcript: {
              status: 'supports',
              supports: me,
              lines: line(2),
              comment: 'The east goes first because of the system change in the north.',
            },
          },
          {
            topic: 'When the board gets the plan',
            claims: [
              { source: me, text: 'After the budget line is agreed on Monday.' },
              { source: them, text: 'Next week.' },
            ],
            transcript: { status: 'not_settled', supports: null, lines: [], comment: '' },
          },
        ],
        body_markdown: latest,
        generated_markdown: latest,
    }),
  )
}

/** A run without a transcript and without disagreements, for the retro. */
function addRetroComparison(db: MockDb, meeting: MockMeeting, created: Date) {
  const me = source('N1', 'Me', null)
  const other = meeting.otherNotes[0]
  const them = source('N2', other?.author ?? 'Colleague B', other?.id ?? null)
  const draft = `## Retro

- Reviews were slow this sprint.
- Keep the Friday demo.
- Try pairing on the larger changes.
`
  db.comparisons.push(
    withChoiceFields({
      id: Math.max(0, ...db.comparisons.map((c) => c.id)) + 1,
      meeting_id: meeting.id,
      job_id: null,
      engine: 'ollama',
      model: 'qwen3:14b',
      template_id: 3,
      created_at: iso(created),
      edited: false,
      edited_at: null,
      transcript_used: false,
      notes_changed: false,
      sources: [me, them],
      shared: [{ text: 'Reviews were slow this sprint.', sources: [me, them] }],
      only_in_one: [
        { text: 'Keep the Friday demo.', source: me },
        { text: 'Try pairing on the larger changes.', source: them },
      ],
      disagreements: [],
      body_markdown: draft,
      generated_markdown: draft,
    }),
  )
}

/** Three notes and no transcript, so the claims sit in three columns without a verdict. */
function addKickoffComparison(db: MockDb, meeting: MockMeeting, created: Date) {
  const [a, b] = meeting.otherNotes
  const me = source('N1', 'Me', null)
  const colleagueA = source('N2', a?.author ?? 'Colleague A', a?.id ?? null)
  const colleagueB = source('N3', b?.author ?? 'Colleague B', b?.id ?? null)
  const none = { status: 'no_transcript' as const, supports: null, lines: [], comment: '' }
  const draft = `## Design sprint kickoff

- The sprint runs two weeks and starts with user interviews.
- Start day and the number of interviews are still to agree.
`
  db.comparisons.push(
    withChoiceFields({
      id: Math.max(0, ...db.comparisons.map((c) => c.id)) + 1,
      meeting_id: meeting.id,
      job_id: null,
      engine: 'claude_api',
      model: 'claude-sonnet',
      template_id: 3,
      created_at: iso(created),
      edited: false,
      edited_at: null,
      transcript_used: false,
      notes_changed: false,
      sources: [me, colleagueA, colleagueB],
      shared: [
        { text: 'The sprint runs two weeks.', sources: [me, colleagueA, colleagueB] },
        { text: 'User interviews come first.', sources: [me, colleagueB] },
      ],
      only_in_one: [
        { text: 'I book the interview rooms.', source: me },
        { text: 'The prototype is tested on tablets too.', source: colleagueA },
        { text: 'The budget for incentives is approved.', source: colleagueA },
        { text: 'A short check-in every Thursday.', source: colleagueB },
      ],
      disagreements: [
        {
          topic: 'When the sprint starts',
          claims: [
            { source: colleagueA, text: 'Wednesday the 14th.' },
            { source: me, text: 'Monday the 12th.' },
            { source: colleagueB, text: 'Monday the 12th, with the kickoff in the afternoon.' },
          ],
          transcript: none,
        },
        {
          topic: 'How many users to interview',
          claims: [
            { source: me, text: 'Five.' },
            { source: colleagueA, text: 'Eight, two per segment.' },
            { source: colleagueB, text: 'Five or six.' },
          ],
          transcript: none,
        },
        {
          topic: 'Who runs the interviews',
          claims: [
            { source: me, text: 'Colleague B, and I take notes.' },
            { source: colleagueB, text: 'Colleague A.' },
          ],
          transcript: none,
        },
      ],
      body_markdown: draft,
      generated_markdown: draft,
    }),
  )
}

function speakers(labels: string[]): Speaker[] {
  return labels.map((label) => ({ label, display_name: null, is_me: label === 'me', added: false, on_mic: label === 'me' }))
}

/** A short thread on the weekly sync, one being answered on the architecture meeting, one failed on the coffee chat. */
function addQuestions(db: MockDb, now: Date, job: (meetingId: number, partial: Partial<Job>) => Job) {
  let id = 1
  const line = (meetingId: number, index: number) => {
    const s = db.meetings.find((m) => m.id === meetingId)?.segments[index]
    return s ? [{ segment_id: s.id, start_ms: s.start_ms, speaker: s.speaker, text: s.text }] : []
  }
  const question = (meetingId: number, text: string, created: Date, rest: Partial<Question>) => {
    db.questions.push({
      id: id++,
      meeting_id: meetingId,
      job_id: null,
      question: text,
      state: 'answered',
      answer_markdown: null,
      citations: [],
      partial: false,
      error: null,
      engine: null,
      asked_engine: null,
      model: null,
      engine_display_name: null,
      destination: null,
      created_at: iso(created),
      answered_at: null,
      ...rest,
    })
  }
  const answered = (engine: EngineName, created: Date) => ({
    state: 'answered' as const,
    engine,
    model: engine === 'claude_api' ? 'claude-sonnet' : 'qwen3:14b',
    answered_at: iso(new Date(created.getTime() + 20_000)),
  })

  const first = at(0, 10, 30, now)
  question(1, 'What did we decide about the export dialog?', first, {
    ...answered('claude_api', first),
    answer_markdown: 'It moves to the next release instead of being rushed. Design has not started on it, and nobody disagreed with moving it.',
    citations: [...line(1, 2), ...line(1, 3)],
  })
  const second = at(0, 10, 32, now)
  question(1, 'And who owns what before the release?', second, {
    ...answered('claude_api', second),
    answer_markdown: [
      '- **Release page:** Speaker 1, by Friday',
      '- **Migration checklist:** you, by Thursday',
      '- **Which exports people use:** Speaker 2 asks support; no date was given.',
    ].join('\n'),
    citations: [...line(1, 10), ...line(1, 11), ...line(1, 5)],
  })

  const done = at(2, 9, 10, now)
  question(6, 'Er fargen på en tagg påkrevd?', done, {
    ...answered('claude_api', done),
    answer_markdown: 'Nei. Fargen er valgfri, og den lagres som heksadesimal.',
    citations: line(6, 3),
  })
  // Never finishes: its start lies in the future, so mock mode always has a question being answered.
  const asking = job(6, { kind: 'ask', step: 'ask', step_index: 0, step_count: 1, state: 'running', progress: 0, progress_known: false, engine: 'claude_api' })
  db.jobStarted.set(asking.id, Number.MAX_SAFE_INTEGER)
  question(6, 'Hvem sjekker sorteringen av æ, ø og å?', at(0, 8, 45, now), { state: 'pending', job_id: asking.id })

  const error = 'Ollama is not running at http://127.0.0.1:11434. Start it and try again.'
  const failed = job(5, { kind: 'ask', step: 'ask', step_index: 0, step_count: 1, state: 'failed', progress_known: false, engine: 'ollama', error })
  question(5, 'Når er flyttingen?', at(1, 11, 0, now), { state: 'failed', error, job_id: failed.id })
}

/**
 * The lines of a summary's action items section, when every line in it is a bullet, as the service
 * reports them; only "## " headings are looked at, which is all the sample summaries use.
 */
export function actionItemLines(body: string): LineRange[] {
  const lines = body.split('\n')
  const ranges: LineRange[] = []
  for (let i = 0; i < lines.length; i++) {
    if (!/^##\s+(Action items|Oppgaver|Aksjonspunkter)\s*$/i.test(lines[i] ?? '')) continue
    let end = i + 1
    while (end < lines.length && !/^#{1,6}\s/.test(lines[end] ?? '')) end++
    if (lines.slice(i + 1, end).every((l) => !l.trim() || /^\s*[-*]\s/.test(l))) ranges.push({ start: i, end })
  }
  return ranges
}

const DAY_MS = 24 * HOUR
const dayOf = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`

/** The first given weekday (0 is Sunday) after a day, as the service reads "Friday". */
function weekdayAfter(day: Date, weekday: number): Date {
  return new Date(day.getFullYear(), day.getMonth(), day.getDate() + (((weekday - day.getDay() + 6) % 7) + 1))
}

function addActionItems(db: MockDb, now: Date) {
  let id = 1
  const startOf = (meetingId: number) => new Date(db.meetings.find((m) => m.id === meetingId)?.started_at ?? now)
  const latest = (meetingId: number) => db.summaries.filter((s) => s.meeting_id === meetingId).at(-1)?.id ?? null
  const item = (meetingId: number, fields: Partial<MockActionItem> & { task: string }) => {
    const start = startOf(meetingId)
    const position = db.actionItems.filter((i) => i.meeting_id === meetingId).length
    const summary = fields.source !== 'manual'
    db.actionItems.push({
      id: id++,
      meeting_id: meetingId,
      position,
      owner: null,
      due_text: null,
      due_date: null,
      due_approximate: false,
      done: false,
      done_at: null,
      source: summary ? 'summary' : 'manual',
      summary_id: summary ? latest(meetingId) : null,
      edited: false,
      owner_is_participant: false,
      in_summary: summary,
      created_at: iso(start),
      updated_at: iso(start),
      ...fields,
    })
  }
  const sync = startOf(1)
  item(1, { task: 'Write the migration checklist', owner: 'me', due_text: 'Thursday', due_date: dayOf(weekdayAfter(sync, 4)), due_approximate: true })
  item(1, { task: 'Ask the support team which exports customers use most', owner: 'Speaker 1' })
  item(1, { task: 'Update the release page with the new scope', owner: 'Speaker 2', due_text: 'Friday', due_date: dayOf(weekdayAfter(sync, 5)), due_approximate: true })

  const design = startOf(4)
  item(4, { task: 'Try the list at 1024 pixels wide', owner: 'me', done: true, done_at: iso(new Date(design.getTime() + 3 * HOUR)) })
  const nextFriday = new Date(design.getFullYear(), design.getMonth(), design.getDate() + 7 - ((design.getDay() + 6) % 7) + 4)
  item(4, { task: 'Write empty-state text for a new install', owner: 'Speaker 1', due_text: 'next week', due_date: dayOf(nextFriday), due_approximate: true })

  const arch = startOf(6)
  item(6, { task: 'Skrive migreringen', owner: 'meg', due_text: 'fredag', due_date: dayOf(weekdayAfter(arch, 5)), due_approximate: true })
  item(6, { task: 'Sjekke at æ, ø og å sorteres riktig', owner: 'Speaker 1' })
  item(6, {
    task: 'Velge farger for de første taggene',
    owner: 'meg',
    done: true,
    done_at: iso(new Date(arch.getTime() + 20 * HOUR)),
    in_summary: false,
  })

  const overdue = new Date(now.getTime() - 2 * DAY_MS)
  item(10, { task: 'Send the pilot plan to the steering group', owner: 'me', due_text: dayOf(overdue), due_date: dayOf(overdue) })

  const monthEnd = new Date(now.getFullYear(), now.getMonth() + 1, 0)
  item(11, { task: 'Book a room for the follow-up workshop', owner: 'me', due_text: 'end of month', due_date: dayOf(monthEnd), due_approximate: true, source: 'manual', in_summary: false })

  const later = new Date(now.getTime() + 12 * DAY_MS)
  item(8, { task: 'Send the receipts to the travel office', due_text: dayOf(later), due_date: dayOf(later), source: 'manual', in_summary: false })
}

export const DEFAULT_SETTINGS: Settings = {
  default_space: 'work',
  default_engine: 'claude_api',
  label_speakers_default: true,
  speaker_labels_max_minutes: 180,
  audio_retention_hours: 24,
  stop_after_silence_min: 0,
  remind_to_tell_others: true,
  notice_calls: true,
  ask_at_meetings: false,
  calls_left_alone: [],
  archive_after_days: null,
  delete_after_days: null,
  default_language: 'en',
  live_transcript: true,
  openvino_model: 'OpenVINO/whisper-large-v3-turbo-int8-ov',
  openvino_model_revision: 'b568445dd5dc8c695bde596f8acbb4694fd6ba64',
  openvino_device: 'GPU',
  ollama_url: 'http://127.0.0.1:11434',
  ollama_model: 'qwen3:14b',
  mic_device: '',
  system_device: '',
  export_dir: '',
  logseq_graph_dir: '',
  obsidian_vault_dir: '',
  logseq_content: 'summary',
}

/** An invented Documents folder, as the service would find it. */
export const MOCK_EXPORT_DIR = 'C:\\Users\\you\\Documents\\AfterWords'

export const DEFAULT_SUMMARY_PROMPT = `Write notes for this meeting from its transcript, in the language of the transcript.
Use only what was said.

Sections: Summary, Decisions, Action items, Open questions.
Leave out a section that has no content.`

export const DEFAULT_COMBINE_PROMPT = `Compare the notes below from the same meeting. Say what they share, what only one has,
and where they disagree. Then write one combined version in the language of the notes.`

export const DEFAULT_RESOLVE_PROMPT = `Update the combined summary below with the choices made for each disagreement.
Change nothing else.`

export const DEVICES: AudioDevices = {
  available: true,
  reason: null,
  mic: ['Microphone (USB headset)', 'Microphone Array (built-in)'],
  system: ['Headphones (USB headset)', 'Speakers (built-in)'],
  mic_device: '',
  system_device: '',
}

/** The engines' own settings and stored keys, as far as the mock needs them; never a key's value. */
export interface MockEngines {
  setupDone: boolean
  ollamaRunning: boolean
  ollamaContextTokens: number
  claudeApi: { model: string; keySet: boolean; keyFromEnv?: boolean; declinedModel?: string }
  openai: { baseUrl: string; name: string; model: string; contextTokens: number; keySet: boolean; serverUp: boolean }
  /** The model that AfterWords runs itself. `started`: when a running download began, with `done` bytes here then. */
  local: { present: boolean; done: number; started: number | null; problem: string | null; error: string | null; tooSmall: boolean }
  /** For trying Test: a fixed outcome per engine, instead of one that follows whether it is ready. */
  tests: Partial<Record<EngineName, { ok: boolean; reason: string | null; elapsedMs: number }>>
  /** Why the model list fails, per engine; without it the list follows the service. */
  noModels: Partial<Record<EngineName, string>>
  /** The engines whose stored key a check found refused. */
  keyRefused: Partial<Record<EngineName, boolean>>
  /** How long a mock test takes to answer. */
  testDelayMs: number
}

export const SUMMARY_MODEL_BYTES = 10_014_755_296
/** How long the whole download takes in the mock. */
export const SUMMARY_DOWNLOAD_MS = 60_000
export const TOO_LITTLE_MEMORY = 'The model needs a PC with 24 GB of memory. This one has 16 GB.'

const KEY_CHECKED_LATER = 'Test checks the key and your credit.'
const KEY_REFUSED = 'The key was refused. Check it and save a new one, or press Test if this one should work.'

export function createEngines(scenario: Scenario): MockEngines {
  const engines: MockEngines = {
    setupDone: scenario !== 'firstrun',
    ollamaRunning: false,
    ollamaContextTokens: 8192,
    claudeApi: { model: 'claude-sonnet-5-6', keySet: true },
    openai: {
      baseUrl: 'https://llm.example.test/v1',
      name: '',
      model: 'example-large',
      contextTokens: 32768,
      keySet: true,
      serverUp: true,
    },
    local: { present: false, done: 0, started: null, problem: null, error: null, tooSmall: false },
    tests: {},
    noModels: {},
    keyRefused: {},
    testDelayMs: 600,
  }
  if (scenario === 'localgeneral') {
    engines.openai = { ...engines.openai, baseUrl: 'http://127.0.0.1:1234/v1', model: 'local-model', keySet: false }
  }
  if (scenario === 'oldmodel') engines.claudeApi.model = 'claude-sonnet-5-5'
  if (scenario === 'firstrun') {
    engines.claudeApi.keySet = false
    engines.openai = { ...engines.openai, baseUrl: '', model: '', keySet: false }
  }
  return engines
}

/** What a service offers, in the order the service sends it. */
export function engineModelList(engines: MockEngines, name: EngineName): EngineModel[] {
  const model = (id: string, label = id, context: number | null = null, recommended = false): EngineModel => ({
    id,
    name: label,
    context_tokens: context,
    recommended,
  })
  if (name === 'ollama') return [model('qwen3:14b', 'qwen3:14b', null, true), model('gemma4:12b')]
  if (name === 'claude_api') {
    return [
      model('claude-sonnet-5-6', 'Claude Sonnet 5.6', 1_000_000, true),
      model('claude-sonnet-5-5', 'Claude Sonnet 5.5', 1_000_000),
      model('claude-opus-5-6', 'Claude Opus 5.6', 1_000_000),
      model('claude-haiku-5-5', 'Claude Haiku 5.5', 1_000_000),
    ]
  }
  switch (hostOf(engines.openai.baseUrl)) {
    case 'api.openai.com':
      return [
        model('gpt-6.2-sol', 'gpt-6.2-sol', 1_050_000, true),
        model('gpt-6.3-astra', 'gpt-6.3-astra', 1_050_000),
        model('gpt-6.1-terra', 'gpt-6.1-terra', 1_050_000),
        model('gpt-6-luna', 'gpt-6-luna', 1_050_000),
      ]
    case 'api.groq.com':
      return [model('openai/gpt-oss-120b', 'openai/gpt-oss-120b', 131_072, true), model('openai/gpt-oss-20b', 'openai/gpt-oss-20b', 131_072)]
    default:
      return [model('example-large'), model('example-small', 'Example Small', 16_000)]
  }
}

function hostOf(url: string): string | null {
  try {
    return new URL(url).hostname.replace(/^\[|\]$/g, '')
  } catch {
    return null
  }
}

export const isLoopback = (host: string) => host === '127.0.0.1' || host === 'localhost' || host === '::1'

/** The service's status rules for each engine, with its wording. */
export function engineStatuses(settings: Settings, engines: MockEngines): EngineStatus[] {
  const status = (
    name: EngineName,
    label: EngineStatus['label'],
    fields: Partial<EngineStatus> & { display_name: string },
    reason: string | null,
    note: string | null = null,
  ): EngineStatus => ({
    name,
    label,
    is_local: false,
    model: '',
    usable: reason == null,
    reason,
    note: reason == null ? note : null,
    hint: null,
    destination: 'this PC',
    host: null,
    uses_key: false,
    key_set: false,
    base_url: null,
    context_tokens: null,
    ...fields,
  })

  const onThisPc = engines.local
  const localModel: EngineStatus = {
    ...status(
      'local',
      'free',
      { display_name: 'On this PC', is_local: true, model: 'Gemma 4 26B' },
      onThisPc.present
        ? null
        : onThisPc.tooSmall
          ? TOO_LITTLE_MEMORY
          : onThisPc.started != null
            ? 'The model is being downloaded.'
            : 'The model is not downloaded yet.',
    ),
    included: !onThisPc.tooSmall,
  }

  const ollamaModel = settings.ollama_model.trim()
  const ollama = status(
    'ollama',
    'free',
    { display_name: 'Ollama on this PC', is_local: true, model: ollamaModel, context_tokens: engines.ollamaContextTokens },
    !ollamaModel
      ? 'No Ollama model is chosen.'
      : engines.ollamaRunning
        ? null
        : `Ollama is not running at ${settings.ollama_url}.`,
  )

  const api = engines.claudeApi
  const claudeApi = status(
    'claude_api',
    'fast',
    {
      display_name: 'Claude (API key)',
      model: api.model,
      destination: 'Anthropic (api.anthropic.com)',
      host: 'api.anthropic.com',
      uses_key: true,
      key_set: api.keySet || api.keyFromEnv === true,
      key_from_env: !api.keySet && api.keyFromEnv === true,
      needs_choice: !api.keySet && api.keyFromEnv === true && !engines.setupDone,
      offer:
        (api.keySet || api.keyFromEnv) && api.model === 'claude-sonnet-5-5' && api.declinedModel !== 'claude-sonnet-5-6'
          ? { model: 'claude-sonnet-5-6', name: 'Sonnet 5.6', current_name: 'Sonnet 5.5' }
          : null,
    },
    !api.keySet && !api.keyFromEnv ? 'No Claude API key is set.' : engines.keyRefused.claude_api ? KEY_REFUSED : null,
    KEY_CHECKED_LATER,
  )

  const o = engines.openai
  const host = o.baseUrl ? hostOf(o.baseUrl) : null
  const local = host != null && isLoopback(host)
  const openai = status(
    'openai',
    'custom',
    {
      display_name: o.name ? o.name : (host ?? 'OpenAI-compatible service'),
      model: o.model,
      is_local: local,
      destination: !host
        ? 'an OpenAI-compatible service (no address set)'
        : local
          ? `this PC (${host})`
          : o.name
            ? `${o.name} (${host})`
            : host,
      host,
      uses_key: true,
      key_set: host ? o.keySet : false,
      base_url: o.baseUrl,
      context_tokens: o.contextTokens,
    },
    !host
      ? 'No service address is set.'
      : !local && !o.keySet
        ? `No API key is set for ${host}.`
        : local && !o.serverUp
          ? `No server answers at ${o.baseUrl}. Start it and try again.`
          : engines.keyRefused.openai
            ? KEY_REFUSED
            : !o.model
              ? 'No model is chosen.'
              : null,
    local ? null : KEY_CHECKED_LATER,
  )
  return [ollama, claudeApi, openai, localModel]
}

/** Where an engine sends text now, as the service fixes it on a job. */
export function destinationKey(settings: Settings, engines: MockEngines, name: EngineName): string {
  if (name === 'claude_api') return 'https://api.anthropic.com:443'
  try {
    const url = new URL(name === 'ollama' ? settings.ollama_url : engines.openai.baseUrl)
    return `${url.protocol}//${url.hostname}:${url.port || (url.protocol === 'https:' ? '443' : '80')}`
  } catch {
    return ''
  }
}

export const MOCK_DATA_DIR = 'C:\\Users\\you\\AppData\\Local\\MeetingNotes'
export const MOCK_BACKUP_DIR = 'D:\\Backups'
const BACKUP_BYTES = 1_874_329_600

const backupFolderName = (d: Date) => {
  const p = (n: number) => String(n).padStart(2, '0')
  return `AfterWords backup ${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}.${p(d.getMinutes())}.${p(d.getSeconds())}`
}

export function backupRecord(folder: string, created: Date, bytes = BACKUP_BYTES): LastBackup {
  return {
    created_at: iso(created),
    folder: `${folder}\\${backupFolderName(created)}`,
    bytes,
    files: 214,
    skipped_recording: 0,
  }
}

function createBackup(scenario: Scenario, now: Date): MockBackup {
  const never = scenario === 'nobackup' || scenario === 'empty' || scenario === 'firstrun'
  const backup: MockBackup = {
    folder: never ? '' : MOCK_BACKUP_DIR,
    last: never ? null : backupRecord(MOCK_BACKUP_DIR, new Date(now.getTime() - 26 * HOUR)),
    lastFailure: null,
    running: null,
    runMs: 3000,
    automaticCount: never ? 0 : 2,
    failNext: null,
    everyDays: 7,
    sound: [4],
  }
  if (scenario === 'backuprunning') {
    // Long enough to look at; started a while ago so the bar is part way.
    backup.runMs = 10 * 60_000
    backup.running = { startedAt: Date.now() - 4 * 60_000, bytesTotal: BACKUP_BYTES, filesTotal: 214 }
  }
  if (scenario === 'backupold') {
    backup.last = backupRecord(MOCK_BACKUP_DIR, new Date(now.getTime() - 9 * 24 * HOUR))
  }
  if (scenario === 'backupfailed') {
    backup.lastFailure = {
      at: iso(new Date(now.getTime() - 2 * HOUR)),
      error: 'The backup stopped: the disk is full. Nothing was kept from this run.',
    }
  }
  return backup
}

function createRestore(scenario: Scenario, now: Date): MockRestore {
  const ago = (hours: number) => new Date(now.getTime() - hours * HOUR)
  const copy = (kind: RestoreItem['kind'], hours: number, bytes: number): RestoreItem => ({
    id: `${kind}:${hours}`,
    kind,
    created_at: iso(ago(hours)),
    bytes,
    contents: kind === 'full' || kind === 'set_aside' ? 'everything' : 'database',
    problem: null,
    expires_at: kind === 'set_aside' ? iso(ago(hours - 30 * 24)) : null,
    path: `C:\\Users\\you\\AppData\\Local\\MeetingNotes\\${kind}\\${hours}`,
  })
  const none = ['empty', 'firstrun', 'nobackup', 'nocopies'].includes(scenario)
  const restore: MockRestore = {
    reason: scenario === 'damaged' || scenario === 'nocopies' ? 'damaged' : null,
    items: none
      ? []
      : [
          copy('daily', 5, 48_300_000),
          copy('full', 26, BACKUP_BYTES),
          copy('daily', 29, 47_900_000),
          copy('daily', 53, 47_100_000),
          copy('upgrade', 75, 46_800_000),
          copy('full', 194, BACKUP_BYTES - 90_000_000),
        ],
    running: null,
    runMs: 3000,
    last: null,
    lastFailure: null,
    failNext: null,
    damaged: false,
  }
  if (scenario === 'restored') {
    const before = copy('set_aside', 1, BACKUP_BYTES)
    restore.items.unshift(before)
    restore.last = {
      restored_at: before.created_at,
      kind: 'full',
      created_at: iso(ago(26)),
      delete_rule_off: true,
      now_sent_to: 'Example service (api.example.com)',
      undo_id: before.id,
    }
  }
  return restore
}

type NewMockMeeting = Omit<
  MockMeeting,
  | 'ended_at'
  | 'has_audio'
  | 'label_speakers'
  | 'labels_state'
  | 'labels_reason'
  | 'note'
  | 'speakers'
  | 'segments'
  | 'started_at'
  | 'recorded'
  | 'otherNotes'
> & {
  start: Date
  recorded?: boolean
  others?: [string, string][]
  note?: string
  speakers?: Speaker[]
  segments?: Segment[]
  has_audio?: boolean
}

export function createDb(scenario: Scenario, now = new Date()): MockDb {
  const db: MockDb = {
    revision: 1,
    meetings: [],
    tags: TAGS.map((t) => ({ ...t })),
    spaces: [
      { key: 'work', name: 'Work', export_dir: '' },
      { key: 'personal', name: 'Personal', export_dir: '' },
    ],
    summaries: [],
    usage: [],
    comparisons: [],
    questions: [],
    jobs: [],
    jobStarted: new Map(),
    settings: { ...DEFAULT_SETTINGS, calls_left_alone: scenario === 'call' ? ['Discord', 'Google Chrome'] : [] },
    engines: createEngines(scenario),
    speakerModelsPresent: false,
    speechModelPresent: scenario !== 'firstrun' && scenario !== 'newpc',
    speechDownloadStarted: null,
    speechDownloadError: null,
    words: ['Kubernetes', 'Grafana', 'OpenVINO', 'Logseq'],
    templates: [
      { id: 1, name: 'summary', label: 'General', own: false, kind: 'summary', prompt: DEFAULT_SUMMARY_PROMPT, is_default: true, has_default: true },
      { id: 3, name: 'combine', label: 'combine', own: false, kind: 'combine', prompt: DEFAULT_COMBINE_PROMPT, is_default: true, has_default: true },
      { id: 5, name: 'resolve', label: 'resolve', own: false, kind: 'resolve', prompt: DEFAULT_RESOLVE_PROMPT, is_default: true, has_default: true },
      ...MOCK_TYPES.map(([id, label]) => ({
        id,
        name: `Default ${label.toLowerCase()}`,
        label,
        own: false,
        kind: 'summary' as const,
        prompt: typePrompt(label),
        is_default: true,
        has_default: true,
      })),
    ],
    devices:
      scenario === 'nomic'
        ? { ...DEVICES, available: false, reason: 'No microphone was found.', mic: [], system: [] }
        : { ...DEVICES },
    recording: null,
    callQuestion: scenario === 'room-meeting' ? { kind: 'meeting', call_id: null, program: null, calendar_meeting: mockCalendar(now).meetings[0] } : scenario.startsWith('call') ? { kind: scenario === 'call-over' ? 'stop' : 'record', call_id: 1, program: 'Microsoft Teams', calendar_meeting: scenario === 'call-calendar' ? mockCalendar(now).meetings[0] : null } : null,
    calendar: scenario === 'calendar' || scenario === 'call-calendar' || scenario === 'room-meeting' ? mockCalendar(now) : scenario === 'outlook' ? { ...NO_CALENDAR, outlook_here: true } : null,
    nextId: 100,
    exported: new Map(),
    exportedParts: null,
    series: [],
    standupFound: new Map(),
    standupLogged: [],
    decisions: [],
    decisionOutcomes: new Map(),
    decisionsSaid: new Map(),
    clipsPlayed: [],
    exportFailure: null,
    logseqDb: { chosen: '', open: '', token: false, running: false },
    speechDevices: [
      { id: 'CPU', name: 'Example Core 7', kind: 'cpu' },
      { id: 'GPU', name: 'Example Graphics (iGPU)', kind: 'integrated' },
    ],
    compareFailure: null,
    choicesFailure: null,
    beforeChoices: false,
    noRetention: false,
    retentionRuns: [],
    appliedChoices: new Map(),
    backup: createBackup(scenario, now),
    restore: createRestore(scenario, now),
    actionItems: [],
  }
  if (scenario === 'empty' || scenario === 'firstrun') return db

  let jobId = 1
  let summaryId = 1
  let segmentId = 1
  let noteId = 1
  const add = (m: NewMockMeeting) => {
    const { start, others, ...rest } = m
    const labelled = (m.speakers ?? []).some((s) => s.label.startsWith('Speaker'))
    const meeting: MockMeeting = {
      ...rest,
      started_at: iso(start),
      ended_at: m.duration_ms != null ? iso(new Date(start.getTime() + m.duration_ms)) : null,
      label_speakers: labelled,
      labels_state: labelled ? 'done' : null,
      labels_reason: null,
      has_audio: m.has_audio ?? false,
      audio_delete_after: m.has_audio && m.status === 'done' ? iso(new Date(start.getTime() + (m.duration_ms ?? 0) + 24 * HOUR)) : null,
      recorded: m.recorded ?? true,
      note: m.note ?? '',
      otherNotes: (others ?? []).map(([author, body]) => ({
        id: noteId++,
        meeting_id: m.id,
        author,
        body_markdown: body,
        created_at: iso(start),
        updated_at: iso(start),
      })),
      speakers: m.speakers ?? [],
      // Each meeting gets its own rows, as in the database, even where the sample lines repeat.
      segments: (m.segments ?? []).map((s) => ({ ...s, id: segmentId++ })),
    }
    db.meetings.push(meeting)
    return meeting
  }
  const job = (meetingId: number, partial: Partial<Job>): Job => {
    const j: Job = {
      id: jobId++,
      meeting_id: meetingId,
      step: 'cleanup',
      step_index: 4,
      step_count: 5,
      kind: 'process',
      with_summary: false,
      state: 'done',
      progress: 1,
      progress_known: measuredStep(partial.step ?? 'cleanup'),
      error: null,
      attempts: 1,
      engine: null,
      applies_choices: false,
      from_backup: false,
    can_stop: false,
    stopped: false,
      ...partial,
    }
    db.jobs.push(j)
    return j
  }
  const summary = (meetingId: number, body: string, engine: EngineName, created: Date) => {
    db.summaries.push({
      id: summaryId++,
      meeting_id: meetingId,
      engine,
      model: engine === 'claude_api' ? 'claude-sonnet' : 'qwen3:14b',
      template_id: 1,
      job_id: null,
      created_at: iso(created),
      body_markdown: body,
      engine_display_name: null,
      destination: null,
    })
  }

  const sync = add({
    id: 1,
    title: 'Weekly sync: release planning',
    start: at(0, 9, 0, now),
    duration_ms: 52 * MIN + 14_000,
    language: 'en',
    space: 'work',
    status: 'done',
    engine: 'claude_api',
    tagIds: [1, 2],
    note: '- Ask about the **dry run** before we commit to week 1\n- Export dialog: check with support\n',
    speakers: speakers(['me', 'Speaker 1', 'Speaker 2']),
    segments: SYNC_SEGMENTS,
    has_audio: true,
  })
  if (scenario === 'calendar') sync.invited = ['Freja Lind', 'Ines Duarte', 'Tomasz Zieliński']
  job(sync.id, {})
  summary(sync.id, SUMMARY_SYNC, 'claude_api', at(0, 10, 4, now))

  const processing = add({
    id: 2,
    title: 'Ukentlig statusmøte med drift: kapasitet og vaktliste for desember',
    start: at(0, 11, 30, now),
    duration_ms: 47 * MIN,
    language: 'no',
    space: 'work',
    status: 'processing',
    engine: 'claude_api',
    tagIds: [6, 1],
    has_audio: true,
  })
  const running = job(processing.id, { step: 'transcribe', step_index: 0, state: 'running', progress: 0.4 })
  // On a new PC the speech model download is part way, as if it started a while ago.
  db.jobStarted.set(running.id, Date.now() - (scenario === 'newpc' ? 0.375 * SPEECH_DOWNLOAD_MS : 0))

  const failed = add({
    id: 3,
    title: 'Vendor demo: document search',
    start: at(0, 8, 0, now),
    duration_ms: 38 * MIN,
    language: 'en',
    space: 'work',
    status: 'failed',
    engine: 'ollama',
    tagIds: [4],
    speakers: speakers(['me', 'others']),
    segments: SYNC_SEGMENTS.slice(0, 4),
    has_audio: true,
  })
  job(failed.id, {
    step: 'summarize',
    step_index: 3,
    state: 'failed',
    progress: 0,
    attempts: 1,
    error: 'Ollama is not running at http://127.0.0.1:11434.',
  })

  const design = add({
    id: 4,
    title:
      'Design review: the meeting list, the recording bar and how processing status is shown when the window is narrow',
    start: at(1, 14, 0, now),
    duration_ms: 1 * HOUR + 12 * MIN,
    language: 'en',
    space: 'work',
    status: 'done',
    engine: 'claude_api',
    tagIds: [3, 1, 2, 5, 7, 9],
    speakers: speakers(['me', 'Speaker 1']),
    segments: DESIGN_SEGMENTS,
  })
  job(design.id, {})
  summary(design.id, SUMMARY_DESIGN, 'claude_api', at(1, 15, 30, now))

  const personal = add({
    id: 5,
    title: 'Kaffeprat om flytting',
    start: at(1, 10, 15, now),
    duration_ms: 24 * MIN,
    language: 'no',
    space: 'personal',
    status: 'done',
    engine: 'ollama',
    tagIds: [],
    speakers: speakers(['me', 'others']),
    segments: NO_SEGMENTS.slice(0, 2),
  })
  job(personal.id, {})
  summary(personal.id, 'Kort prat om flyttingen i januar. Ingen beslutninger.', 'ollama', at(1, 10, 50, now))

  const arch = add({
    id: 6,
    title: 'Arkitekturmøte: datamodell for tagger',
    start: at(3, 13, 0, now),
    duration_ms: 41 * MIN,
    language: 'no',
    space: 'work',
    status: 'done',
    engine: 'claude_api',
    tagIds: [5],
    speakers: speakers(['me', 'others']),
    segments: NO_SEGMENTS,
    note: 'Husk å sjekke sortering av æ, ø og å.',
  })
  job(arch.id, { kind: 'redo', step: 'summarize', step_index: 3 })
  summary(arch.id, SUMMARY_NO_V1, 'ollama', at(3, 14, 0, now))
  summary(arch.id, SUMMARY_NO_V2, 'claude_api', at(2, 9, 0, now))

  const queued = add({
    id: 7,
    title: 'Quarterly planning',
    start: at(8, 9, 0, now),
    duration_ms: 1 * HOUR + 31 * MIN,
    language: null,
    space: 'work',
    status: 'queued',
    engine: 'claude_api',
    tagIds: [2],
    has_audio: true,
  })
  job(queued.id, { step: 'transcribe', step_index: 0, state: 'queued', progress: 0 })

  const budget = add({
    id: 8,
    title: 'Budget follow-up',
    start: at(40, 15, 0, now),
    duration_ms: 18 * MIN,
    language: 'en',
    space: 'personal',
    status: 'done',
    engine: 'claude_api',
    tagIds: [9],
    speakers: speakers(['me', 'others']),
    segments: SYNC_SEGMENTS.slice(0, 3),
  })
  summary(budget.id, SUMMARY_BUDGET, 'claude_api', at(40, 15, 30, now))
  job(budget.id, {
    kind: 'redo',
    step: 'summarize',
    step_index: 3,
    state: 'failed',
    progress: 0,
    engine: 'ollama',
    error: 'No Ollama model is chosen.',
  })

  const rollout = add({
    id: 10,
    title: 'Steering group: rollout plan',
    start: at(4, 10, 0, now),
    duration_ms: 34 * MIN,
    language: 'en',
    space: 'work',
    status: 'done',
    engine: 'claude_api',
    tagIds: [2],
    speakers: speakers(['me', 'others']),
    segments: ROLLOUT_SEGMENTS,
    note: ROLLOUT_NOTE,
    others: [['Colleague A', ROLLOUT_OTHER]],
  })
  job(rollout.id, {})
  summary(rollout.id, SUMMARY_ROLLOUT, 'claude_api', at(4, 10, 40, now))
  addRolloutComparisons(db, rollout, at(4, 11, 0, now), at(4, 11, 30, now))
  job(rollout.id, { kind: 'compare', step: 'compare', step_index: 0, step_count: 1 })

  add({
    id: 11,
    title: 'Planning workshop',
    start: at(5, 13, 0, now),
    duration_ms: null,
    language: null,
    space: 'work',
    status: 'done',
    recorded: false,
    engine: 'claude_api',
    tagIds: [2],
    note: WORKSHOP_NOTE,
    others: [
      ['Colleague A', WORKSHOP_OTHER_A],
      ['Colleague B', WORKSHOP_OTHER_B],
    ],
  })

  add({
    id: 12,
    title: 'Call with the supplier',
    start: at(6, 15, 30, now),
    duration_ms: null,
    language: null,
    space: 'work',
    status: 'done',
    recorded: false,
    engine: 'claude_api',
    tagIds: [4],
  })

  const retro = add({
    id: 13,
    title: 'Team retro',
    start: at(7, 14, 0, now),
    duration_ms: null,
    language: null,
    space: 'work',
    status: 'done',
    recorded: false,
    engine: 'ollama',
    tagIds: [1],
    note: '- Reviews took too long this sprint\n- Keep the Friday demo\n',
    others: [['Colleague B', '- Reviews were slow\n- Try pairing on the larger changes\n']],
  })
  addRetroComparison(db, retro, at(7, 15, 0, now))
  job(retro.id, {
    kind: 'compare',
    step: 'compare',
    step_index: 0,
    step_count: 1,
    state: 'failed',
    progress: 0,
    engine: 'ollama',
    error: 'Ollama is not running at http://127.0.0.1:11434.',
  })

  const kickoff = add({
    id: 14,
    title: 'Design sprint kickoff',
    start: at(9, 10, 0, now),
    duration_ms: null,
    language: null,
    space: 'work',
    status: 'done',
    recorded: false,
    engine: 'claude_api',
    tagIds: [3],
    note: KICKOFF_NOTE,
    others: [
      ['Colleague A', KICKOFF_OTHER_A],
      ['Colleague B', KICKOFF_OTHER_B],
    ],
  })
  addKickoffComparison(db, kickoff, at(9, 11, 0, now))
  job(kickoff.id, { kind: 'compare', step: 'compare', step_index: 0, step_count: 1 })

  addQuestions(db, now, job)
  addActionItems(db, now)

  addUsage(db, now)

  if (scenario === 'retention') addOldMeetings(db, now, add)
  if (scenario === 'standup') addStandups(db, now)
  if (scenario === 'said') addSaid(db, now, add, summary)

  if (scenario === 'recording' || scenario === 'nosignal' || scenario === 'lowdisk' || scenario === 'series') {
    const live = add({
      id: 9,
      title: 'Standup',
      start: new Date(now.getTime() - 14 * MIN - 32_000),
      duration_ms: null,
      language: null,
      space: 'work',
      status: 'recording',
      engine: 'claude_api',
      tagIds: [1],
      note: 'Blocked on the migration review.\n\n',
    })
    db.recording = {
      meetingId: live.id,
      state: 'recording',
      startedAt: Date.now() - 14 * MIN - 32_000,
      pausedMs: 0,
      pausedAt: null,
      micSilent: scenario === 'nosignal',
      lowSpaceMin: scenario === 'lowdisk' ? 40 : undefined,
    }
  }
  // Enough series and types of one's own that the menus which list them get long.
  if (scenario === 'manyseries') {
    const names = ['Architecture forum', 'Board update', 'Customer council', 'Design review', 'Hiring', 'One-on-one with Kari', 'Platform team', 'Release planning', 'Security round', 'Team standup', 'Vendor follow-up']
    names.forEach((name, i) => db.series.push({ id: 90 + i, name, kind: 'other', type_id: null }))
    const last: Record<number, number> = { 1: 97, 3: 100, 4: 93 }
    for (const m of db.meetings) if (last[m.id]) m.series_id = last[m.id]
  }
  // The meeting being recorded follows two others that left something to do.
  if (scenario === 'series') {
    db.series.push({ id: 90, name: 'Release planning', kind: 'other', type_id: null })
    for (const m of db.meetings) if ([9, 1, 4].includes(m.id)) Object.assign(m, { series_id: 90, title: m.id === 9 ? 'Release planning' : m.title })
  }
  return db
}

/** Meetings from more than a year ago, some archived by the rule, one kept, with the archive rule on. */
function addOldMeetings(db: MockDb, now: Date, add: (m: NewMockMeeting) => MockMeeting) {
  const daysAgo = (days: number) => new Date(now.getTime() - days * 24 * HOUR)
  const old = (id: number, title: string, days: number, extra: Partial<NewMockMeeting> = {}) =>
    add({
      id,
      title,
      start: daysAgo(days),
      duration_ms: 40 * 60_000,
      language: 'en',
      space: 'work',
      status: 'done',
      engine: 'claude_api',
      tagIds: [],
      ...extra,
    })
  old(20, 'Budget review 2025', 400, { archived_at: iso(daysAgo(35)) })
  old(21, 'Onboarding plan', 520, { archived_at: iso(daysAgo(155)) })
  old(22, 'Contract with the hosting provider', 900, { keep: true })
  old(23, 'Office move', 820)
  db.settings = { ...db.settings, archive_after_days: 365 }
  db.retentionRuns.push({ ran_at: iso(new Date(now.getTime() - 5 * HOUR)), outcome: 'done', archived: 1, deleted: 0, reason: null })
}

export interface MockSeries {
  id: number
  name: string
  kind: 'other' | 'standup'
  type_id?: number | null
}

const SUMMARY_LAUNCH = `## Summary

The new website goes live on 14 March. The old one stays readable for a month, so that links in printed material keep working.

## Decisions

- The website goes live on 14 March.
- The old website stays readable for a month.
- Prices are shown without a login.

## Action items

- Write the text for the front page - Nora - Friday
- Order the security test - me - 2 March
- Ask the printer about the new brochure - Jonas - not stated
- Move the domain - Jonas - Wednesday
- Send the newsletter - Nora - not stated
`

const LAUNCH_SEGMENTS = segments([
  ['me', 'Okay, the new website. Today we need a date, and somebody for each thing that is left.', 24],
  ['Nora', 'The design is done. What is missing is the text for the front page.', 31],
  ['Jonas', 'And the security test. Nobody has ordered it yet.', 38],
  ['Nora', 'I can write the front page. You will have it on Friday.', 47],
  ['me', 'Good. I will order the security test, and it has to be booked by 2 March.', 52],
  ['Jonas', 'Then 14 March is realistic for going live.', 33],
  ['Nora', 'Yes, 14 March works for me too.', 21],
  ['me', 'Then we say 14 March. What happens to the old website?', 44],
  ['Jonas', 'We should keep it readable for a month. The brochures still link to it.', 36],
  ['me', 'Agreed, one month. Who talks to the printer about the new brochure?', 49],
  ['Nora', 'I know them, I can ask.', 28],
  ['me', 'Great. The domain has to be moved as well, before we go live.', 41],
  ['Jonas', 'I will do that the week before.', 35],
  ['me', 'Then we are done. Thank you both.', 12],
])

/** A meeting whose tasks and decisions say where they were said, with one of each thing to check. */
function addSaid(db: MockDb, now: Date, add: (m: NewMockMeeting) => MockMeeting, summary: (meetingId: number, body: string, engine: EngineName, created: Date) => void) {
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 8, 30)
  const launch = add({
    id: 24,
    title: 'New website: what is left',
    start,
    duration_ms: 9 * 60_000,
    language: 'en',
    space: 'work',
    status: 'done',
    engine: 'claude_api',
    tagIds: [],
    speakers: speakers(['me', 'Nora', 'Jonas']).map((s) => (s.is_me ? s : { ...s, display_name: s.label })),
    segments: LAUNCH_SEGMENTS,
  })
  summary(launch.id, SUMMARY_LAUNCH, 'claude_api', new Date(start.getTime() + 12 * 60_000))
  const said = (lines: number[], doubts: WhereSaid['doubts'] = []): WhereSaid => ({
    lines: lines.flatMap((i) => {
      const s = launch.segments[i]
      return s ? [{ segment_id: s.id, start_ms: s.start_ms, speaker: s.speaker, text: s.text }] : []
    }),
    doubts,
  })
  const friday = dayOf(weekdayAfter(start, 5))
  const tasks: (Pick<MockActionItem, 'task' | 'owner' | 'said'> & Partial<MockActionItem>)[] = [
    { task: 'Write the text for the front page', owner: 'Nora', due_text: 'Friday', due_date: friday, due_approximate: true, said: said([3]) },
    { task: 'Order the security test', owner: 'me', due_text: '2 March', due_date: `${String(now.getFullYear())}-03-02`, said: said([2, 4]) },
    { task: 'Ask the printer about the new brochure', owner: 'Jonas', said: said([9, 10], [{ kind: 'owner', what: 'Jonas' }]) },
    { task: 'Move the domain', owner: 'Jonas', due_text: 'Wednesday', due_date: dayOf(weekdayAfter(start, 3)), due_approximate: true, said: said([11, 12], [{ kind: 'date', what: 'Wednesday' }]) },
    { task: 'Send the newsletter', owner: 'Nora', said: said([], [{ kind: 'not_found', what: null }]) },
  ]
  tasks.forEach((task, position) =>
    db.actionItems.push({
      id: 200 + position,
      meeting_id: launch.id,
      position,
      due_text: null,
      due_date: null,
      due_approximate: false,
      done: false,
      done_at: null,
      source: 'summary',
      summary_id: db.summaries.at(-1)?.id ?? null,
      edited: false,
      owner_is_participant: true,
      in_summary: true,
      created_at: iso(start),
      updated_at: iso(start),
      ...task,
    }),
  )
  db.series.push({ id: 92, name: 'Website', kind: 'other', type_id: null })
  launch.series_id = 92
  const logged: [string, WhereSaid][] = [
    ['The website goes live on 14 March.', said([5, 6, 7])],
    ['The old website stays readable for a month.', said([8, 9])],
  ]
  logged.forEach(([text, where], i) => {
    const decision = { id: 300 + i, series_id: 92, number: i + 1, title: text, status: 'agreed' as const }
    const version = { id: 310 + i, decision_id: decision.id, meeting_id: launch.id, kind: 'agreed' as const, text, person: null, decided_on: dayOf(start), number: i + 1, series_id: 92, said: where }
    db.decisions.push({ ...decision, versions: [version] })
    const key = [...new Set(text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [])].join(' ')
    db.decisionOutcomes.set(`${String(launch.id)}:${key}`, { outcome: 'recorded', versionId: version.id })
  })
  db.decisionsSaid.set(`${String(launch.id)}:Prices are shown without a login.`, said([], [{ kind: 'not_found', what: null }]))
}

/** A standup series: the release sync has updates to go through, the vendor demo logged some the day before. */
function addStandups(db: MockDb, now: Date) {
  db.series.push({ id: 90, name: 'Team standup', kind: 'standup', type_id: STANDUP_TYPE_ID })
  for (const m of db.meetings) if (m.id === 1 || m.id === 3) m.series_id = 90
  db.standupFound.set(1, [
    { person: 'Kari', part: 'done', text: 'Finished the export dialog' },
    { person: 'Kari', part: 'next', text: 'Start on the migration script' },
    { person: 'Ola', part: 'done', text: 'Reviewed the backup settings' },
    { person: 'Ola', part: 'blocker', text: 'Still waiting for the test database' },
  ])
  const yesterday = new Date(now.getTime() - 86_400_000).toISOString().slice(0, 10)
  db.standupLogged.push(
    { id: 1, meeting_id: 3, said_on: yesterday, person: 'Kari', part: 'next', text: 'Finish the export dialog' },
    { id: 2, meeting_id: 3, said_on: yesterday, person: 'Ola', part: 'blocker', text: 'Waiting for the test database' },
  )
}

/** Use of three engines over some months: a priced service, one on this PC and one with no known price. */
function addUsage(db: MockDb, now: Date) {
  const claude = { engine: 'claude_api' as const, engineName: 'Claude (API key)', model: 'claude-sonnet-5-5', basis: 'list' as const }
  const ollama = { engine: 'ollama' as const, engineName: 'Ollama on this PC', model: 'qwen3:14b', basis: 'local' as const }
  const other = { engine: 'openai' as const, engineName: 'llm.example.test', model: 'example-large', basis: 'unknown' as const }
  const count = (at: Date, by: typeof claude | typeof ollama | typeof other, purpose: MockUse['purpose'], input: number, output: number, meetingId: number | null = null, summaryId: number | null = null) => {
    const cost = by.basis === 'list' ? (input * 2 + output * 10) / 1_000_000 : by.basis === 'local' ? 0 : null
    db.usage.push({ ...by, at, purpose, input, output, cost, meetingId, summaryId, run: String(db.usage.length) })
  }
  for (let back = 3; back >= 1; back--) {
    const day = new Date(now.getFullYear(), now.getMonth() - back, 12, 10)
    for (let i = 0; i < 6 + back; i++) count(day, claude, 'summary', 15_400 + i * 1_310, 4_100 + i * 230)
    for (let i = 0; i < 4; i++) count(day, claude, 'ask', 14_200, 640)
    count(day, ollama, 'summary', 6_100, 1_250)
  }
  const summaries = db.summaries.filter((s) => s.engine !== 'edited')
  for (const [i, s] of summaries.entries()) {
    // The same day for all, so this month is never empty on its first days.
    count(now, s.engine === 'claude_api' ? { ...claude, model: s.model } : ollama, 'summary', 17_850 + i * 940, 4_420 + i * 170, s.meeting_id, s.id)
  }
  count(now, { ...claude, model: 'claude-sonnet' }, 'ask', 18_300, 710, 1)
  count(now, { ...claude, model: 'claude-sonnet' }, 'compare', 21_400, 5_900, 10)
  count(now, other, 'ask', 9_800, 520, 3)
}

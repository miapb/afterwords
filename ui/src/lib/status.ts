import { isPhone } from './system'
import type { EngineName, Job, Meeting, RecordingStatus } from '../api/types'
import { formatPercent, languageName } from './format'

const STEP_LABELS: Record<string, string> = {
  transcribe: 'Transcribing',
  label: 'Labelling speakers',
  merge: 'Merging tracks',
  summarize: 'Writing summary',
  cleanup: 'Cleaning up',
  compare: 'Comparing notes',
  ask: 'Answering a question',
}

export function stepLabel(step: string): string {
  return STEP_LABELS[step] ?? step
}

/** What a running step does instead of its usual work; an older service sends neither. */
const ACTIVITY_LABELS: Record<string, string> = {
  downloading_speaker_model: 'Downloading the speaker model',
  downloading_speech_model: 'Downloading the speech model',
  preparing_transcription: 'Getting ready to transcribe',
}

/** "312 of 828 MB", or "828 MB" before any bytes are counted; empty when the service does not say the size. */
export function downloadedText(progress: number | null, totalBytes: number | null | undefined): string {
  if (!totalBytes || totalBytes <= 0) return ''
  const total = Math.max(1, Math.round(totalBytes / 1_000_000))
  if (progress == null) return `${total} MB`
  return `${Math.min(total, Math.round((clamp(progress) * totalBytes) / 1_000_000))} of ${total} MB`
}

/** Whether the running step reports progress. An older service does not say; its steps all counted. */
export function progressKnown(job: Job): boolean {
  return (job.progress_known as boolean | undefined) !== false
}

/** Roughly how long each step of a meeting's first processing takes: transcribing is most of the wait. */
const STEP_WEIGHTS: Record<string, number> = { transcribe: 70, label: 15, merge: 1, summarize: 12, cleanup: 2 }

/**
 * Progress over the whole pipeline, 0 to 1. A summary redo only runs that step, so its own progress is
 * used, as is the speech model's download, which comes once before the work. A step without measurable
 * progress holds the bar where the step began. `labels`: whether speakers are labelled in this meeting.
 */
export function overallProgress(job: Job, labels = true): number {
  const step = progressKnown(job) ? clamp(job.progress) : 0
  const whole = job.kind === 'process' || job.language != null
  if ((job.kind === 'redo' && !whole) || job.step_index == null || job.step_count <= 0) return step
  if (job.activity === 'downloading_speech_model') return step
  if (whole && job.step in STEP_WEIGHTS) {
    const weights = Object.entries(STEP_WEIGHTS).map(([name, w]) => [name, name === 'label' && !labels ? 0 : w] as const)
    const total = weights.reduce((sum, [, w]) => sum + w, 0)
    const index = weights.findIndex(([name]) => name === job.step)
    const before = weights.slice(0, index).reduce((sum, [, w]) => sum + w, 0)
    return clamp((before + step * (weights[index]?.[1] ?? 0)) / total)
  }
  return clamp((job.step_index + step) / job.step_count)
}

/**
 * The one rule for a running job's words, used wherever it shows: the step, its position, and the bar's
 * percent when the step reports progress; an ellipsis instead when it cannot, as one engine call cannot.
 */
export function workingText(what: string, detail: string, measured: boolean): string {
  const text = detail ? `${what}, ${detail}` : what
  return measured ? text : `${text}…`
}

const clamp = (n: number) => Math.min(1, Math.max(0, Number.isFinite(n) ? n : 0))

/** The service keeps the error's class name in front, as in "EngineError: …": not for people. */
export const withoutClass = (error: string) => error.trim().replace(/^[A-Z][A-Za-z]*(Error|CutOff|Lost): /, '')

const jobError = (error: string | null | undefined) => (error?.trim() ? withoutClass(error) : 'No reason was given.')

export type MeetingState =
  | { kind: 'recording' }
  /** `again`: the language a processed meeting is transcribed in once more. `redo`: only its summary. */
  /** `model`: it waits for the summary model, which is being downloaded. */
  | { kind: 'queued'; redo: boolean; labels: boolean; again: string | null; model?: true }
  | {
      kind: 'processing'
      redo: boolean
      labels: boolean
      again: string | null
      step: string
      /** The step in fewer words, for the narrow meeting list. */
      listStep: string
      /** Position and percent, for workingText. */
      detail: string
      /** The bar's value as text; empty when the step has no measurable progress. */
      percent: string
      progress: number
      /** The step reports progress; otherwise the bar holds and shows that work goes on. */
      measured: boolean
    }
  /** `stopped`: the person stopped the transcription; nothing went wrong. */
  | { kind: 'failed'; stopped: boolean; redo: boolean; labels: boolean; again: string | null; summary: boolean; step: string; error: string; engine: EngineName }
  /** Notes being compared: the recording, transcript and summary are done and usable. */
  | { kind: 'comparing'; queued: boolean }
  | { kind: 'done' }

/**
 * What to show for a meeting. `live` is the job from the polled state snapshot, which carries
 * progress between list refetches. `speechModelBytes` is the speech model's size from the setup
 * status, for the bytes of its first download.
 */
export function meetingState(meeting: Meeting, live?: Job, speechModelBytes?: number | null): MeetingState {
  if (meeting.status === 'recording') return { kind: 'recording' }
  const job = live ?? meeting.job
  // The service marks the meeting queued and processing while it compares; that says nothing about
  // the recording, and a failed comparison shows only in the compare area.
  if (job?.kind === 'compare') {
    if (job.state === 'running' || job.state === 'queued') return { kind: 'comparing', queued: job.state === 'queued' }
    return { kind: 'done' }
  }
  // Transcribed again in a language the person chose.
  const again = job?.language ? languageName(job.language) : null
  const redo = job?.kind === 'redo' && again == null
  // Speaker labels added to a processed meeting: its transcript and summary stay usable meanwhile.
  const labels = job?.kind === 'label'
  if (job?.state === 'running') {
    const measured = progressKnown(job)
    const progress = overallProgress(job, meeting.label_speakers)
    const percent = measured ? formatPercent(progress) : ''
    const position = redo || job.step_index == null ? '' : `Step ${job.step_index + 1} of ${job.step_count}`
    const rewriting = again != null && job.step === 'transcribe'
    const step =
      (job.activity ? ACTIVITY_LABELS[job.activity] : undefined) ??
      (rewriting ? `Transcribing again in ${again}` : stepLabel(job.step))
    const bytes =
      job.activity === 'downloading_speech_model'
        ? downloadedText(measured ? job.progress : null, speechModelBytes)
        : ''
    const done = bytes || (percent && `${percent} done`)
    return {
      kind: 'processing',
      redo,
      labels,
      again,
      step: job.activity === 'downloading_speech_model' ? `${step} (one time)` : step,
      listStep: job.activity === 'preparing_transcription' ? 'Getting ready' : rewriting && !job.activity ? 'Transcribing again' : step,
      detail: [position, done].filter(Boolean).join(', '),
      percent,
      progress,
      measured,
    }
  }
  if (job?.state === 'queued')
    return { kind: 'queued', redo, labels, again, ...(job.activity === 'waiting_for_model' && { model: true as const }) }
  // Nothing is missing, and without the sound nothing can be tried again, unless a backup has it.
  if (again != null && job?.state === 'failed' && job.step === 'transcribe' && !meeting.has_audio && !job.from_backup)
    return { kind: 'done' }
  if (meeting.status === 'failed' || job?.state === 'failed') {
    return {
      kind: 'failed',
      stopped: job?.stopped ?? false,
      // Once the new transcript is in, only its summary is left, and that can be tried with another engine.
      redo: redo || (again != null && job?.step === 'summarize'),
      labels,
      again,
      // Only the summary is missing: the transcript and notes are usable.
      summary: redo || job?.step === 'summarize',
      step: job ? stepLabel(job.step) : '',
      error: jobError(job?.error),
      // The engine a retry would use: the job's own, or the meeting's.
      engine: job?.engine ?? meeting.engine,
    }
  }
  if (meeting.status === 'queued') return { kind: 'queued', redo: false, labels: false, again: null }
  if (meeting.status === 'processing') {
    return {
      kind: 'processing',
      redo: false,
      labels: false,
      again: null,
      step: 'Processing',
      listStep: 'Processing',
      detail: '',
      percent: '',
      progress: 0,
      measured: false,
    }
  }
  return { kind: 'done' }
}

/** What failed and why, in a sentence. */
export function failureText(state: Extract<MeetingState, { kind: 'failed' }>, meeting: Meeting): string {
  const reason = state.error.replace(/\.$/, '')
  if (state.again != null && meeting.job?.step === 'transcribe')
    return `This meeting could not be transcribed again in ${state.again}: ${reason}. The transcript and the summary you had are still here.`
  const what = state.summary
    ? 'The summary could not be written'
    : state.labels
      ? 'Speaker labels could not be added'
      : `Processing stopped${state.step ? ` at ${state.step.toLowerCase()}` : ''}`
  return `${what}: ${reason}.`
}

/** The meeting has been processed; a redo, labels or a new transcription that failed leaves it so. */
export function isProcessed(state: MeetingState): boolean {
  return state.kind === 'done' || (state.kind === 'failed' && (state.redo || state.labels || state.again != null))
}

/** choices: the job updates the combined summary with the owner's choices instead of comparing. */
export type CompareRun =
  | { kind: 'idle' }
  | { kind: 'queued'; choices: boolean }
  | { kind: 'running'; choices: boolean; progress: number; percent: string; measured: boolean }
  | { kind: 'failed'; choices: boolean; error: string }

/** The meeting's comparison job, when its latest job is one. */
export function compareRun(meeting: Meeting, live?: Job): CompareRun {
  const job = live ?? meeting.job
  if (job?.kind !== 'compare') return { kind: 'idle' }
  // An older service does not send it.
  const choices = job.applies_choices as boolean | undefined ?? false
  switch (job.state) {
    case 'queued':
      return { kind: 'queued', choices }
    case 'running': {
      const measured = progressKnown(job)
      const progress = overallProgress(job)
      return { kind: 'running', choices, progress, percent: measured ? formatPercent(progress) : '', measured }
    }
    case 'failed':
      return { kind: 'failed', choices, error: jobError(job.error) }
    case 'done':
      return { kind: 'idle' }
  }
}

/**
 * Each meeting's own job. A question never is: it leaves the meeting as it is, as the
 * service's `job` does.
 */
export function liveJobsByMeeting(jobs: readonly Job[] | undefined): Map<number, Job> {
  const map = new Map<number, Job>()
  for (const job of jobs ?? []) {
    // Running first in the snapshot, so the first one per meeting wins.
    if (job.kind !== 'ask' && !map.has(job.meeting_id)) map.set(job.meeting_id, job)
  }
  return map
}

/** How long the last state answer is trusted. */
export const STALE_AFTER_MS = 4000

/**
 * - connecting: no answer yet, and it is still early
 * - unknown: no answer at all, and the service is failing or slow
 * - stale: there was an answer, but the last poll failed or it is too old
 */
export type LiveLink = 'connecting' | 'fresh' | 'stale' | 'unknown'

export function liveLink(input: { heardAt: number | null; failing: boolean; startedAt: number; now: number }): LiveLink {
  const { heardAt, failing, startedAt, now } = input
  if (heardAt == null) return failing || now - startedAt >= STALE_AFTER_MS ? 'unknown' : 'connecting'
  return failing || now - heardAt > STALE_AFTER_MS ? 'stale' : 'fresh'
}

/** What to say while the recorder cannot save the audio, short enough for the recording window too. */
export function saveProblemText(problem: RecordingStatus['save_problem']): { short: string; full: string } | null {
  if (!problem) return null
  return problem === 'disk_full'
    ? {
        short: 'Not saving: disk full',
        full: 'The recording is not being saved because the disk is full. Free up some space and it goes on by itself.',
      }
    : {
        short: 'Not saving',
        full: 'The recording is not being saved. The app keeps trying. Stop to keep what was saved so far.',
      }
}

/** What to say after Stop, while the service could not write it down yet; null when it did, as nearly always. */
export function stopProblemText(recording: RecordingStatus | undefined): { short: string; full: string } | null {
  if (!recording?.active || recording.state !== 'stopped' || !recording.save_problem) return null
  return recording.save_problem === 'disk_full'
    ? {
        short: 'Stopped, but the disk is full',
        full: 'The recording has stopped, but the disk is full. Free up some space, and the transcript and the summary are made by themselves.',
      }
    : {
        short: 'Stopped, but not saved yet',
        full: 'The recording has stopped, but could not be saved yet. The app keeps trying.',
      }
}

/** Said from the start of a recording on an almost full disk. The number is what fitted at the start. */
export function lowSpaceText(minutes: number | null | undefined): string | null {
  if (minutes == null) return null
  const room = minutes < 1 ? 'less than a minute' : minutes === 1 ? 'about 1 minute' : `about ${String(minutes)} minutes`
  return `The disk is almost full. It had room for ${room} when this recording started.`
}

/** Which tracks a running recording takes in; `missing` when one of them is silent. */
export function recordedTracks(status: Pick<RecordingStatus, 'mic_active' | 'system_active' | 'save_problem'>): {
  text: string
  missing: boolean
} {
  const { mic_active: mic, system_active: system } = status
  if (status.save_problem) return { text: 'The recording is not being saved', missing: true }
  if (isPhone()) return mic ? { text: 'Microphone', missing: false } : { text: 'The microphone is not being recorded', missing: true }
  if (mic && system) return { text: 'Microphone and computer audio', missing: false }
  if (mic) return { text: 'Microphone only: computer audio is not being recorded', missing: true }
  if (system) return { text: 'Computer audio only: the microphone is not being recorded', missing: true }
  return { text: 'Nothing is being recorded: no microphone or computer audio', missing: true }
}

/** Why a meeting can't be deleted now, or null. The service has the same rule. */
export function whyNotDeleted(state: MeetingState, answering: boolean): string | null {
  if (state.kind === 'recording') return 'Stop the recording first'
  if (state.kind === 'processing') return 'Wait until processing is done'
  if (state.kind === 'comparing' && !state.queued) return 'Wait until the comparison is done'
  return answering ? 'Wait until the answer is written' : null
}

/** A question about the meeting is being answered. */
export const isAnswering = (jobs: readonly Job[] | undefined, meetingId: number) =>
  jobs?.some((j) => j.meeting_id === meetingId && j.kind === 'ask' && j.state === 'running') ?? false

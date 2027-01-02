import type { Job, Meeting } from '../api/types'
import { compareRun, downloadedText, isProcessed, liveJobsByMeeting, liveLink, lowSpaceText, meetingState, overallProgress, recordedTracks, STALE_AFTER_MS, workingText } from './status'

const job = (partial: Partial<Job> = {}): Job => ({
  id: 1,
  meeting_id: 1,
  step: 'transcribe',
  step_index: 0,
  step_count: 5,
  kind: 'process',
  state: 'running',
  progress: 0,
  progress_known: true,
  error: null,
  attempts: 1,
  engine: null,
  with_summary: false,
  applies_choices: false,
  from_backup: false,
  on_this_pc: false,
  can_stop: false,
  stopped: false,
  ...partial,
})

const meeting = (partial: Partial<Meeting> = {}): Meeting => ({
  id: 1,
  title: 'Sync',
  started_at: '2026-03-02T09:00:00Z',
  ended_at: null,
  duration_ms: null,
  language: null,
  space: 'work',
  status: 'done',
  recorded: true,
  engine: 'claude_api',
  label_speakers: false,
  has_audio: false,
  labels_state: null,
  labels_reason: null,
  label_speakers_editable: false,
  audio_delete_after: null,
  audio_deleted_at: null,
  archived: false,
  keep: false,
  tags: [],
  job: null,
  ...partial,
})

describe('overallProgress', () => {
  it('counts finished steps plus the current one, each for about as long as it takes', () => {
    expect(overallProgress(job({ step_index: 0, progress: 0.5 }))).toBeCloseTo(0.35)
    expect(overallProgress(job({ step: 'summarize', step_index: 3, progress: 0.5 }))).toBeCloseTo(0.92)
    expect(overallProgress(job({ step: 'cleanup', step_index: 4, progress: 1 }))).toBe(1)
  })

  it('leaves out the labelling when the meeting has none', () => {
    expect(overallProgress(job({ progress: 1 }), false)).toBeCloseTo(70 / 85)
    expect(overallProgress(job({ step: 'merge', step_index: 2, progress: 0 }), false)).toBeCloseTo(70 / 85)
  })

  it('shows the download of the speech model as itself', () => {
    expect(overallProgress(job({ progress: 0.5, activity: 'downloading_speech_model' }))).toBe(0.5)
  })

  it('uses the step progress for a redo and for an unknown step', () => {
    expect(overallProgress(job({ kind: 'redo', step: 'summarize', step_index: 3, progress: 0.4 }))).toBeCloseTo(0.4)
    expect(overallProgress(job({ step: 'mystery', step_index: null, progress: 0.3 }))).toBeCloseTo(0.3)
  })
})

describe('a step without measurable progress', () => {
  const summarizing = job({ step: 'summarize', step_index: 3, progress: 0.9, progress_known: false })

  it('holds the bar where the step began and gives no percent', () => {
    expect(overallProgress(summarizing)).toBeCloseTo(0.86)
    expect(meetingState(meeting({ status: 'processing' }), summarizing)).toMatchObject({
      kind: 'processing',
      step: 'Writing summary',
      detail: 'Step 4 of 5',
      percent: '',
      measured: false,
    })
  })

  it('counts all steps of a meeting that is transcribed again', () => {
    const again = job({ kind: 'redo', language: 'no', progress: 0.5 })
    expect(overallProgress(again)).toBeCloseTo(0.35)
    expect(overallProgress(job({ kind: 'redo', language: 'no', step: 'summarize', step_index: 3, progress: 0.5 }))).toBeCloseTo(0.92)
  })

  it('makes a redo and a comparison wait at zero, in words only', () => {
    const redo = job({ kind: 'redo', step: 'summarize', step_index: 3, progress: 0.5, progress_known: false })
    expect(meetingState(meeting(), redo)).toMatchObject({ detail: '', percent: '', progress: 0, measured: false })
    const compare = job({ kind: 'compare', step: 'compare', step_index: 0, step_count: 1, progress: 0.1, progress_known: false })
    expect(compareRun(meeting(), compare)).toEqual({ kind: 'running', choices: false, progress: 0, percent: '', measured: false })
  })

  it('counts a job from an older service that does not say as measured', () => {
    const old = { ...job({ progress: 0.5 }), progress_known: undefined } as unknown as Job
    expect(meetingState(meeting({ status: 'processing' }), old)).toMatchObject({ measured: true, percent: '41%' })
  })
})

describe('workingText', () => {
  it('gives the bar percent with a measured step and an ellipsis without one', () => {
    expect(workingText('Transcribing', 'step 1 of 5, 8% done', true)).toBe('Transcribing, step 1 of 5, 8% done')
    expect(workingText('Writing summary', 'step 4 of 5', false)).toBe('Writing summary, step 4 of 5…')
    expect(workingText('Writing summary', '', false)).toBe('Writing summary…')
  })
})

describe('meetingState', () => {
  it('shows a running job with its step and position', () => {
    const state = meetingState(meeting({ status: 'processing' }), job({ progress: 0.4 }))
    expect(state).toMatchObject({ kind: 'processing', step: 'Transcribing', detail: 'Step 1 of 5, 33% done', percent: '33%', measured: true, redo: false })
  })

  it('prefers the live job from the state snapshot over the listed one', () => {
    const listed = meeting({ status: 'processing', job: job({ progress: 0.1 }) })
    expect(meetingState(listed, job({ progress: 0.9 }))).toMatchObject({ detail: 'Step 1 of 5, 74% done' })
  })

  it('shows a failed meeting with the safe error text', () => {
    const failed = meeting({
      status: 'failed',
      job: job({ state: 'failed', step: 'summarize', step_index: 3, error: 'Ollama is not running.' }),
    })
    expect(meetingState(failed)).toEqual({
      kind: 'failed',
      redo: false,
      labels: false,
      again: null,
      step: 'Writing summary',
      error: 'Ollama is not running.',
      engine: 'claude_api',
      stopped: false,
      summary: true,
    })
  })

  it('tells a transcription the person stopped from a fault', () => {
    const stopped = meeting({ status: 'failed', job: job({ state: 'failed', stopped: true, error: 'Stopped by you.' }) })
    expect(meetingState(stopped)).toMatchObject({ kind: 'failed', stopped: true, summary: false })
  })

  it('says that it gets ready before the first percent', () => {
    const preparing = job({ activity: 'preparing_transcription', progress_known: false })
    expect(meetingState(meeting({ status: 'processing' }), preparing)).toMatchObject({
      step: 'Getting ready to transcribe',
      listStep: 'Getting ready',
      detail: 'Step 1 of 5',
      measured: false,
    })
  })

  it('names the engine a retry would use: the job engine before the meeting engine', () => {
    const failed = meeting({ engine: 'claude_api', job: job({ state: 'failed', kind: 'redo', engine: 'ollama' }) })
    expect(meetingState(failed)).toMatchObject({ kind: 'failed', redo: true, engine: 'ollama' })
  })

  it.each([
    ['EngineError: Ollama is not running.', 'Ollama is not running.'],
    ['AnswerCutOff: Ollama stopped at its answer length limit.', 'Ollama stopped at its answer length limit.'],
    ['Ollama: not running.', 'Ollama: not running.'],
    ['KeyError', 'KeyError'],
  ])('says %s without the class name', (error, shown) => {
    expect(meetingState(meeting({ status: 'failed', job: job({ state: 'failed', error }) }))).toMatchObject({ error: shown })
  })

  it('names the language of a meeting that is transcribed again', () => {
    const again = job({ kind: 'redo', language: 'no', progress: 0.5 })
    expect(meetingState(meeting(), again)).toMatchObject({
      kind: 'processing',
      redo: false,
      again: 'Norwegian',
      step: 'Transcribing again in Norwegian',
      listStep: 'Transcribing again',
      detail: 'Step 1 of 5, 41% done',
    })
    expect(meetingState(meeting(), { ...again, activity: 'preparing_transcription' })).toMatchObject({ step: 'Getting ready to transcribe', listStep: 'Getting ready' })
    expect(meetingState(meeting(), { ...again, step: 'label', step_index: 1 })).toMatchObject({ step: 'Labelling speakers', listStep: 'Labelling speakers' })
    expect(meetingState(meeting({ status: 'queued' }), { ...again, state: 'queued' })).toMatchObject({ kind: 'queued', redo: false, again: 'Norwegian' })
  })

  it('leaves only the summary to do again once the new transcript is in', () => {
    const failed = job({ kind: 'redo', language: 'no', state: 'failed', error: 'The key was refused.' })
    expect(meetingState(meeting({ has_audio: true, job: failed }))).toMatchObject({ kind: 'failed', redo: false, summary: false })
    const written = { ...failed, step: 'summarize', step_index: 3 }
    expect(meetingState(meeting({ job: written }))).toMatchObject({ kind: 'failed', redo: true, summary: true })
  })

  it('leaves a new transcription that failed as it is once there is no sound to try again', () => {
    const failed = job({ kind: 'redo', language: 'no', state: 'failed', error: 'No model.' })
    const kept = meetingState(meeting({ has_audio: true, job: failed }))
    expect(kept).toMatchObject({ kind: 'failed', again: 'Norwegian', summary: false })
    expect(isProcessed(kept)).toBe(true)
    expect(meetingState(meeting({ job: failed }))).toEqual({ kind: 'done' })
    // Its summary is still missing.
    expect(meetingState(meeting({ job: { ...failed, step: 'summarize' } }))).toMatchObject({ kind: 'failed', summary: true })
  })

  it('shows a failed redo on a meeting that is still done', () => {
    const done = meeting({ status: 'done', job: job({ state: 'failed', kind: 'redo', step: 'summarize', error: null }) })
    expect(meetingState(done)).toMatchObject({ kind: 'failed', redo: true, error: 'No reason was given.' })
  })

  it('tells a speaker-label job apart and counts only its own steps', () => {
    const running = job({ kind: 'label', step: 'label', step_index: 0, step_count: 2, progress: 0.5 })
    expect(meetingState(meeting({ status: 'processing' }), running)).toMatchObject({
      kind: 'processing',
      labels: true,
      redo: false,
      step: 'Labelling speakers',
      detail: 'Step 1 of 2, 25% done',
      progress: 0.25,
    })
    const failed = meeting({ status: 'done', job: job({ kind: 'label', state: 'failed', step: 'label', error: 'No token.' }) })
    expect(meetingState(failed)).toMatchObject({ kind: 'failed', labels: true, error: 'No token.' })
    expect(meetingState(meeting({ status: 'queued', job: job({ kind: 'label', state: 'queued' }) }))).toEqual({
      kind: 'queued',
      redo: false,
      labels: true,
      again: null,
    })
  })

  it('says when the label step downloads the speaker model, with the download progress', () => {
    const downloading = job({
      kind: 'label',
      step: 'label',
      step_index: 0,
      step_count: 2,
      progress: 0.4,
      activity: 'downloading_speaker_model',
    })
    expect(meetingState(meeting({ status: 'processing' }), downloading)).toMatchObject({
      kind: 'processing',
      step: 'Downloading the speaker model',
      detail: 'Step 1 of 2, 20% done',
    })
    const labelling = { ...downloading, activity: null, progress: 0 }
    expect(meetingState(meeting({ status: 'processing' }), labelling)).toMatchObject({ step: 'Labelling speakers' })
  })

  it('says when the transcribe step downloads the speech model, in megabytes when the size is known', () => {
    const downloading = job({ progress: 0.377, activity: 'downloading_speech_model' })
    expect(meetingState(meeting({ status: 'processing' }), downloading, 828_096_445)).toMatchObject({
      kind: 'processing',
      step: 'Downloading the speech model (one time)',
      detail: 'Step 1 of 5, 312 of 828 MB',
      measured: true,
    })
    // Without the size (an older service's setup, or a model other than the default): the percent.
    expect(meetingState(meeting({ status: 'processing' }), downloading, null)).toMatchObject({
      step: 'Downloading the speech model (one time)',
      detail: 'Step 1 of 5, 38% done',
    })
    // No bytes counted yet, or a library that cannot count them: no megabytes that never move.
    const uncounted = { ...downloading, progress: 0, progress_known: false }
    expect(meetingState(meeting({ status: 'processing' }), uncounted, 828_096_445)).toMatchObject({
      step: 'Downloading the speech model (one time)',
      detail: 'Step 1 of 5, 828 MB',
      measured: false,
    })
    const transcribing = { ...downloading, activity: null, progress: 0 }
    expect(meetingState(meeting({ status: 'processing' }), transcribing, 828_096_445)).toMatchObject({
      step: 'Transcribing',
      detail: 'Step 1 of 5, 0% done',
    })
  })

  it('shows the usual step for an older service that sends no activity', () => {
    const older = job({ progress: 0.5 })
    delete older.activity
    expect(meetingState(meeting({ status: 'processing' }), older, 828_096_445)).toMatchObject({
      step: 'Transcribing',
      detail: 'Step 1 of 5, 41% done',
    })
  })

  it('shows recording before anything else', () => {
    expect(meetingState(meeting({ status: 'recording' }), job())).toEqual({ kind: 'recording' })
  })

  it('is done when the last job finished', () => {
    expect(meetingState(meeting({ job: job({ state: 'done', progress: 1 }) }))).toEqual({ kind: 'done' })
  })
})

describe('liveJobsByMeeting', () => {
  it('keeps the first (running) job per meeting', () => {
    const map = liveJobsByMeeting([job({ id: 1, meeting_id: 4 }), job({ id: 2, meeting_id: 4, state: 'queued' })])
    expect(map.get(4)?.id).toBe(1)
  })
})

describe('liveLink', () => {
  const startedAt = 1_000_000

  it('is connecting before the first answer, then unknown once that takes too long or fails', () => {
    expect(liveLink({ heardAt: null, failing: false, startedAt, now: startedAt + 500 })).toBe('connecting')
    expect(liveLink({ heardAt: null, failing: false, startedAt, now: startedAt + STALE_AFTER_MS })).toBe('unknown')
    expect(liveLink({ heardAt: null, failing: true, startedAt, now: startedAt + 10 })).toBe('unknown')
  })

  it('is fresh after a recent answer and stale when the poll fails or the answer gets old', () => {
    const heardAt = startedAt + 2000
    expect(liveLink({ heardAt, failing: false, startedAt, now: heardAt + 1000 })).toBe('fresh')
    expect(liveLink({ heardAt, failing: true, startedAt, now: heardAt + 1000 })).toBe('stale')
    expect(liveLink({ heardAt, failing: false, startedAt, now: heardAt + STALE_AFTER_MS + 1 })).toBe('stale')
  })
})

describe('lowSpaceText', () => {
  it('says how much fitted at the start, and nothing when there was room', () => {
    expect(lowSpaceText(null)).toBeNull()
    expect(lowSpaceText(undefined)).toBeNull()
    expect(lowSpaceText(40)).toBe('The disk is almost full. It had room for about 40 minutes when this recording started.')
    expect(lowSpaceText(1)).toContain('about 1 minute when')
    expect(lowSpaceText(0)).toContain('less than a minute')
  })
})

describe('recordedTracks', () => {
  it('names both tracks, and says so when one is silent', () => {
    expect(recordedTracks({ mic_active: true, system_active: true, save_problem: null })).toEqual({
      text: 'Microphone and computer audio',
      missing: false,
    })
    const micOnly = recordedTracks({ mic_active: true, system_active: false, save_problem: null })
    expect(micOnly.missing).toBe(true)
    expect(micOnly.text).toMatch(/^Microphone only/)
    expect(recordedTracks({ mic_active: false, system_active: true, save_problem: null })).toMatchObject({ missing: true })
    expect(recordedTracks({ mic_active: false, system_active: false, save_problem: null })).toMatchObject({ missing: true })
  })
})

describe('ask jobs', () => {
  it('are never the live job of the meeting, so a failed redo keeps showing while a question is answered', () => {
    const ask = job({ id: 9, meeting_id: 1, kind: 'ask', step: 'ask', step_count: 1, state: 'running' })
    const live = liveJobsByMeeting([ask, job({ id: 3, meeting_id: 2, state: 'running' })])
    expect(live.has(1)).toBe(false)
    expect(live.get(2)?.id).toBe(3)
    const redo = job({ kind: 'redo', step: 'summarize', state: 'failed', error: 'No model.' })
    expect(meetingState(meeting({ job: redo }), live.get(1))).toMatchObject({ kind: 'failed', redo: true })
  })
})

describe('compare jobs', () => {
  const compare = (partial: Partial<Job>) => job({ kind: 'compare', step: 'compare', step_count: 1, engine: 'claude_api', ...partial })

  it('are neither processing nor a failure in the list', () => {
    expect(meetingState(meeting({ status: 'processing' }), compare({ progress: 0.5 }))).toEqual({ kind: 'comparing', queued: false })
    expect(meetingState(meeting({ status: 'queued' }), compare({ state: 'queued' }))).toEqual({ kind: 'comparing', queued: true })
    expect(meetingState(meeting(), compare({ state: 'failed', error: 'No model.' }))).toEqual({ kind: 'done' })
  })

  it('give the compare area its run, progress and reason', () => {
    expect(compareRun(meeting({ job: compare({ state: 'queued' }) }))).toEqual({ kind: 'queued', choices: false })
    expect(compareRun(meeting(), compare({ state: 'queued', applies_choices: true }))).toEqual({ kind: 'queued', choices: true })
    expect(compareRun(meeting(), compare({ progress: 0.5 }))).toMatchObject({ kind: 'running', progress: 0.5 })
    expect(compareRun(meeting(), compare({ state: 'failed', error: ' Ollama is not running. ' }))).toEqual({
      kind: 'failed',
      choices: false,
      error: 'Ollama is not running.',
    })
    expect(compareRun(meeting(), compare({ state: 'done', progress: 1 }))).toEqual({ kind: 'idle' })
    expect(compareRun(meeting(), job({ state: 'failed' }))).toEqual({ kind: 'idle' })
  })
})

describe('downloadedText', () => {
  it('gives whole megabytes of the size, and nothing without a size', () => {
    expect(downloadedText(0, 828_096_445)).toBe('0 of 828 MB')
    expect(downloadedText(1, 828_096_445)).toBe('828 of 828 MB')
    expect(downloadedText(1.2, 828_096_445)).toBe('828 of 828 MB')
    expect(downloadedText(0.5, null)).toBe('')
    expect(downloadedText(0.5, 0)).toBe('')
  })
})

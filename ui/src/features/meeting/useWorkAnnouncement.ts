import { useState } from 'react'
import type { Job, MeetingDetail } from '../../api/types'
import { failureText, type MeetingState } from '../../lib/status'

/** The work under way, with the summary there was when it began. */
interface Work {
  jobId: number | null
  summaryId: number | null
}

/**
 * Text for a live region: that the open meeting's summary is ready, or what failed. Said once, when the
 * page sees the work end, and not for a meeting that was done or had failed when it was opened.
 */
export function useWorkAnnouncement(detail: MeetingDetail, state: MeetingState, liveJob: Job | undefined): string {
  const working = state.kind === 'recording' || state.kind === 'queued' || state.kind === 'processing'
  const summaryId = detail.summary?.id ?? null
  const jobId = (liveJob ?? detail.meeting.job)?.id ?? null
  const [work, setWork] = useState<Work | null>(working ? { jobId, summaryId } : null)
  const [message, setMessage] = useState('')
  if (working && work?.jobId !== jobId) {
    // Emptied, so the same words are read out again after another try.
    setMessage('')
    setWork({ jobId, summaryId: work ? work.summaryId : summaryId })
  } else if (!working && work != null) {
    setWork(null)
    setMessage(endText(detail, state, work))
  }
  return message
}

function endText({ meeting, summary }: MeetingDetail, state: MeetingState, work: Work): string {
  if (state.kind === 'failed') return state.stopped ? '' : failureText(state, meeting)
  if (summary && summary.id !== work.summaryId) return 'The summary is ready.'
  // A new transcription of a processed meeting that the person stopped leaves no job behind.
  if (meeting.job?.id !== work.jobId) return ''
  // Without the sound it can't be tried again, so the page shows the meeting as done.
  if (meeting.job.state === 'failed')
    return 'This meeting could not be transcribed again. The transcript and the summary you had are still here.'
  return summary || meeting.job.kind === 'label' ? '' : 'Processing is done. This meeting has no summary.'
}

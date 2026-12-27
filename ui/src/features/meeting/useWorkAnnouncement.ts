import { useState } from 'react'
import type { MeetingDetail } from '../../api/types'
import { failureText, type MeetingState } from '../../lib/status'

/**
 * Text for a live region: that the open meeting's summary is ready, or what failed. Said when the work
 * ends while the meeting is open, and not for a meeting that was already done or had failed.
 */
export function useWorkAnnouncement(detail: MeetingDetail, state: MeetingState): string {
  const working = state.kind === 'recording' || state.kind === 'queued' || state.kind === 'processing'
  const summaryId = detail.summary?.id ?? null
  const [work, setWork] = useState(working ? { summaryId, labels: false } : null)
  const [message, setMessage] = useState('')
  const labels = (state.kind === 'queued' || state.kind === 'processing') && state.labels
  if (working && work?.labels !== labels) {
    // Emptied, so the same words are read out again after another try.
    setMessage('')
    setWork({ summaryId: work ? work.summaryId : summaryId, labels })
  } else if (!working && work != null) {
    setWork(null)
    setMessage(endText(detail, state, work.labels && work.summaryId === summaryId))
  }
  return message
}

function endText(detail: MeetingDetail, state: MeetingState, onlyLabels: boolean): string {
  // The person stopped it, so there is nothing to tell.
  if (state.kind === 'failed') return state.stopped ? '' : failureText(state, detail.meeting)
  if (onlyLabels) return ''
  return detail.summary ? 'The summary is ready.' : 'Processing is done. This meeting has no summary.'
}

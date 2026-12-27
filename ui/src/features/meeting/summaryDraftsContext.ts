import { createContext, useCallback, useContext, useSyncExternalStore } from 'react'
import type { QueryClient } from '@tanstack/react-query'
import { saveSummary } from '../../api/queries'
import type { Summary } from '../../api/types'
import { NoteDrafts } from '../../lib/noteDrafts'

const SAVE_AFTER_MS = 1500

/** Edited summaries not yet stored, by meeting. The editor may close before they are, as when the meeting is left. */
export class SummaryDrafts extends NoteDrafts {
  /** The version the next save builds on, and what it holds. */
  private readonly versions: Map<number, Pick<Summary, 'id' | 'body_markdown'>>

  constructor(queryClient: QueryClient) {
    const versions: SummaryDrafts['versions'] = new Map()
    super({
      delayMs: SAVE_AFTER_MS,
      save: async (meetingId, text) => {
        const version = versions.get(meetingId)
        if (!version) throw new Error('The summary was not opened for editing.')
        // An emptied field is not saved: the summary stays as it was.
        if (!text.trim() || version.body_markdown === text) return
        const saved = await saveSummary(queryClient, meetingId, { base_id: version.id, body_markdown: text })
        versions.set(meetingId, { id: saved.id, body_markdown: text })
      },
    })
    this.versions = versions
  }

  /** Starts editing this version, unless a text of the person still waits to be saved. */
  start(meetingId: number, { id, body_markdown }: Summary) {
    if (!this.get(meetingId)) this.versions.set(meetingId, { id, body_markdown })
  }
}

export const SummaryDraftsContext = createContext<SummaryDrafts | null>(null)

export function useSummaryDrafts(): SummaryDrafts {
  const drafts = useContext(SummaryDraftsContext)
  if (!drafts) throw new Error('useSummaryDrafts needs the Providers')
  return drafts
}

export function useSummaryDraft(meetingId: number) {
  const drafts = useSummaryDrafts()
  const get = useCallback(() => drafts.get(meetingId), [drafts, meetingId])
  return useSyncExternalStore(drafts.subscribe, get)
}

import { QueryClientProvider, type QueryClient } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import { CombinedDraftsContext, createCombinedDrafts, type CombinedDrafts } from '../features/meeting/combinedDraftsContext'
import { createNoteDrafts, NoteDraftsContext } from '../features/meeting/noteDraftsContext'
import { createPendingDeletes, PendingDeletesContext } from '../features/meeting/pendingDeletesContext'
import { SummaryDrafts, SummaryDraftsContext } from '../features/meeting/summaryDraftsContext'
import type { NoteDrafts } from '../lib/noteDrafts'
import type { PendingDeletes } from '../lib/pendingDeletes'
import { isRestoring } from '../shell/shell'
import { createQueryClient } from './queryClient'

declare global {
  interface Window {
    /** Called by the desktop shell before it closes the window: true when the notes, combined drafts and edited summaries are saved. Also sends deletes still waiting for Undo. */
    meetingNotes?: { flushNotes: () => Promise<boolean> }
  }
}

export function Providers({ children, client }: { children: ReactNode; client?: QueryClient }) {
  const [queryClient] = useState(() => client ?? createQueryClient())
  const [drafts] = useState(() => createNoteDrafts(queryClient))
  const [combined] = useState(() => createCombinedDrafts(queryClient))
  const [summaries] = useState(() => new SummaryDrafts(queryClient))
  const [deletes] = useState(() => createPendingDeletes(queryClient, [drafts, summaries]))
  useSaveOnLeave(drafts, combined, summaries, deletes)
  return (
    <QueryClientProvider client={queryClient}>
      <NoteDraftsContext value={drafts}>
        <CombinedDraftsContext value={combined}>
          <SummaryDraftsContext value={summaries}>
            <PendingDeletesContext value={deletes}>{children}</PendingDeletesContext>
          </SummaryDraftsContext>
        </CombinedDraftsContext>
      </NoteDraftsContext>
    </QueryClientProvider>
  )
}

function useSaveOnLeave(drafts: NoteDrafts, combined: CombinedDrafts, summaries: SummaryDrafts, deletes: PendingDeletes) {
  useEffect(() => {
    const flush = () => {
      void drafts.flushAll()
      void combined.flushAll()
      void summaries.flushAll()
    }
    const onHidden = () => {
      if (document.visibilityState === 'hidden') flush()
    }
    const onPageHide = () => {
      flush()
      void deletes.flushAll()
    }
    const warn = (event: BeforeUnloadEvent) => {
      if (!isRestoring() && (drafts.hasPending() || combined.hasPending() || summaries.hasPending())) event.preventDefault()
    }
    window.meetingNotes = {
      flushNotes: async () => {
        // A failed delete leaves the meeting on disk, which loses nothing; only unsaved text may stop the close.
        const [saved] = await Promise.all([
          Promise.all([drafts.flushAll(), combined.flushAll(), summaries.flushAll()]),
          deletes.flushAll(),
        ])
        return saved.every(Boolean)
      },
    }
    document.addEventListener('visibilitychange', onHidden)
    window.addEventListener('pagehide', onPageHide)
    window.addEventListener('beforeunload', warn)
    return () => {
      delete window.meetingNotes
      document.removeEventListener('visibilitychange', onHidden)
      window.removeEventListener('pagehide', onPageHide)
      window.removeEventListener('beforeunload', warn)
    }
  }, [drafts, combined, summaries, deletes])
}

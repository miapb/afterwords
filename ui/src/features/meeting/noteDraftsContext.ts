import { createContext, useCallback, useContext, useSyncExternalStore } from 'react'
import type { QueryClient } from '@tanstack/react-query'
import { keys, saveNote } from '../../api/queries'
import type { MeetingDetail } from '../../api/types'
import { cacheShown } from '../../lib/cacheShown'
import { NoteDrafts } from '../../lib/noteDrafts'

export const NoteDraftsContext = createContext<NoteDrafts | null>(null)

export function createNoteDrafts(queryClient: QueryClient) {
  return new NoteDrafts({
    save: async (meetingId, text) => {
      await saveNote(meetingId, text)
      // Note saves do not move the revision. Cancel a refetch that may carry the older note, then
      // put the saved text in the cache.
      await queryClient.cancelQueries({ queryKey: keys.meeting(meetingId) })
      queryClient.setQueryData<MeetingDetail>(keys.meeting(meetingId), (old) => {
        if (!old) return old
        // The service marks the comparison too; this saves fetching the whole meeting again.
        const changed = old.comparison && old.note !== text ? { ...old.comparison, notes_changed: true } : old.comparison
        return { ...old, note: text, comparison: changed }
      })
      void queryClient.invalidateQueries({ queryKey: ['search'] })
      void queryClient.invalidateQueries({ queryKey: keys.compareInfo(meetingId) })
      await cacheShown()
    },
  })
}

export function useNoteDrafts(): NoteDrafts {
  const drafts = useContext(NoteDraftsContext)
  if (!drafts) throw new Error('useNoteDrafts needs the Providers')
  return drafts
}

export function useNoteDraft(meetingId: number) {
  const drafts = useNoteDrafts()
  const get = useCallback(() => drafts.get(meetingId), [drafts, meetingId])
  return useSyncExternalStore(drafts.subscribe, get)
}

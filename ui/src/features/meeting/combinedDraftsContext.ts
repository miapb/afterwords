import { createContext, useCallback, useContext, useSyncExternalStore } from 'react'
import type { QueryClient } from '@tanstack/react-query'
import { keys, saveCombinedDraft } from '../../api/queries'
import type { Comparison, MeetingDetail } from '../../api/types'
import { cacheShown } from '../../lib/cacheShown'
import { NoteDrafts } from '../../lib/noteDrafts'

/** Combined drafts typed but not yet stored, by meeting and comparison version. */
export type CombinedDrafts = NoteDrafts<string>

export const combinedKey = (meetingId: number, comparisonId: number) => `${meetingId}/${comparisonId}`

export const CombinedDraftsContext = createContext<CombinedDrafts | null>(null)

export function createCombinedDrafts(queryClient: QueryClient): CombinedDrafts {
  return new NoteDrafts<string>({
    save: async (key, text) => {
      const [meetingId = -1, comparisonId = -1] = key.split('/').map(Number)
      const saved = await saveCombinedDraft(meetingId, comparisonId, text)
      // As for notes: a refetch already on its way may carry the older draft.
      await queryClient.cancelQueries({ queryKey: keys.meeting(meetingId) })
      const apply = (old: Comparison) => ({ ...old, body_markdown: text, edited: saved.edited })
      queryClient.setQueryData<MeetingDetail>(keys.meeting(meetingId), (old) =>
        old?.comparison?.id === comparisonId ? { ...old, comparison: apply(old.comparison) } : old,
      )
      queryClient.setQueryData<Comparison>(keys.comparison(meetingId, comparisonId), (old) => (old ? apply(old) : old))
      for (const queryKey of [keys.compareInfo(meetingId), keys.comparisons(meetingId), ['search'], ['export']]) {
        void queryClient.invalidateQueries({ queryKey })
      }
      await cacheShown()
    },
  })
}

/**
 * Saves the meeting's typed notes, then its combined draft, before something reads them from the
 * service (an export, a comparison). Null when both are stored; otherwise what was not saved and why.
 */
export async function saveTypedText(
  notes: NoteDrafts,
  combined: CombinedDrafts,
  meetingId: number,
  comparisonId: number | null,
): Promise<{ what: string; error: unknown } | null> {
  if (!(await notes.saveNow(meetingId))) return { what: 'Notes', error: notes.get(meetingId)?.error }
  if (comparisonId == null) return null
  const key = combinedKey(meetingId, comparisonId)
  if (!(await combined.saveNow(key))) return { what: 'Combined summary', error: combined.get(key)?.error }
  return null
}

export function useCombinedDrafts(): CombinedDrafts {
  const drafts = useContext(CombinedDraftsContext)
  if (!drafts) throw new Error('useCombinedDrafts needs the Providers')
  return drafts
}

export function useCombinedDraft(key: string) {
  const drafts = useCombinedDrafts()
  const get = useCallback(() => drafts.get(key), [drafts, key])
  return useSyncExternalStore(drafts.subscribe, get)
}

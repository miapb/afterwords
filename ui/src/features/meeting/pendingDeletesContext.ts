import { createContext, useContext, useSyncExternalStore } from 'react'
import type { QueryClient } from '@tanstack/react-query'
import { deleteMeeting } from '../../api/queries'
import type { NoteDrafts } from '../../lib/noteDrafts'
import { PendingDeletes, type PendingDeletesState } from '../../lib/pendingDeletes'
import { quickCompares } from './quickCompares'
import { unsentQuestions } from './unsentQuestions'

export const PendingDeletesContext = createContext<PendingDeletes | null>(null)

export function createPendingDeletes(queryClient: QueryClient, drafts: Pick<NoteDrafts, 'discard'>[] = []) {
  return new PendingDeletes({
    remove: async (id) => {
      await deleteMeeting(queryClient, id)
      // The next meeting can get the same id, and a text that could not be saved would then go there.
      for (const typed of drafts) typed.discard(id)
      unsentQuestions.delete(id)
      quickCompares.delete(id)
    },
  })
}

export function usePendingDeletes(): PendingDeletes {
  const deletes = useContext(PendingDeletesContext)
  if (!deletes) throw new Error('usePendingDeletes needs the Providers')
  return deletes
}

export function usePendingDeletesState(): PendingDeletesState {
  const deletes = usePendingDeletes()
  return useSyncExternalStore(deletes.subscribe, deletes.get)
}

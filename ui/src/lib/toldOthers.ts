import { useSyncExternalStore } from 'react'

// The meeting whose reminder to tell the others was closed, or whose notice was copied. One is enough, as only
// one recording runs at a time. Kept where every window sees it, so it holds after a reload too.
const KEY = 'meetingnotes.toldOthers'
const listeners = new Set<() => void>()
// Used when nothing can be stored.
let kept: string | null = null

function read(): string | null {
  try {
    return window.localStorage.getItem(KEY)
  } catch {
    return kept
  }
}

function write(value: string | null) {
  kept = value
  try {
    if (value === null) window.localStorage.removeItem(KEY)
    else window.localStorage.setItem(KEY, value)
  } catch {
    // It then lasts until the app closes.
  }
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  // Written by another window.
  window.addEventListener('storage', listener)
  return () => {
    listeners.delete(listener)
    window.removeEventListener('storage', listener)
  }
}

/** No reminder for this recording any more. */
export const markOthersTold = (meetingId: number) => write(String(meetingId))

/** For when no recording runs: a deleted meeting's id can be given to the next one. */
export const forgetOthersTold = () => write(null)

export const useOthersTold = (meetingId: number): boolean => useSyncExternalStore(subscribe, read) === String(meetingId)

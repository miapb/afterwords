import { useCallback, useEffect, useState } from 'react'

interface Outcome {
  said: string
  /** Where the keyboard goes on, asked for once the page has changed. */
  next: () => HTMLElement | null | undefined
}

/**
 * For an action that takes away the button that did it. `done` says what happened, through `said` in a live
 * region, and puts the focus on what is there now, unless the person has already gone somewhere else.
 */
export function useOutcome() {
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  useEffect(() => {
    const at = document.activeElement
    // A button in a dialog that has just closed holds the focus a moment longer.
    if (outcome && (!at || at === document.body || at.closest('dialog:not([open])'))) outcome.next()?.focus()
  }, [outcome])
  const done = useCallback((said: string, next: Outcome['next']) => setOutcome({ said, next }), [])
  return { said: outcome?.said ?? '', done }
}

export type Done = ReturnType<typeof useOutcome>['done']

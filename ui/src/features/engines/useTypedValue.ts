import { useRef, useState, type RefObject } from 'react'

interface Options {
  /** What is stored now. */
  saved: string
  /** Hears whether the value typed last was saved, once nothing of this field is on its way any more. */
  track: (saved: Promise<boolean>) => void
  /** Counts the services chosen from the buttons. What still waits when another is chosen was not meant for that one. */
  choices: RefObject<number>
}

/** Sends the value. Resolves to null when saved, otherwise to what is wrong. */
type Save = (value: string) => Promise<string | null>

export type TypedValue = ReturnType<typeof useTypedValue>

/**
 * A typed value that is saved when the person is done with it. Values go one at a time: one that is
 * corrected while the one before is being saved waits for that answer, and is saved after it.
 */
export function useTypedValue({ saved, track, choices }: Options) {
  const [draft, setDraft] = useState<string | null>(null)
  const [refused, setRefused] = useState<{ value: string; problem: string } | null>(null)
  const sending = useRef(false)
  const waiting = useRef<{ value: string; save: Save; choice: number } | null>(null)

  // It is about the value that was sent, so not about what was typed since, and a saved value never has one.
  const typed = draft?.trim()
  const error = refused && typed === refused.value && typed !== saved.trim() ? refused.problem : null

  const run = async (first: string, save: Save) => {
    let stored = saved.trim()
    let problem: string | null = null
    let next: { value: string; save: Save } | null = { value: first, save }
    while (next) {
      const value: string = next.value
      problem = value === stored ? null : await next.save(value)
      if (problem === null) {
        stored = value
        // What was typed since stays.
        setDraft((now) => (now?.trim() === value ? null : now))
      }
      setRefused(problem === null ? null : { value, problem })
      const later = waiting.current
      waiting.current = null
      // Enter and the blur after it give the same value twice.
      next = later && later.value !== value && later.choice === choices.current ? later : null
    }
    sending.current = false
    return problem === null
  }

  const forget = () => {
    setDraft(null)
    setRefused(null)
  }

  return {
    draft,
    error,
    type: (text: string) => {
      setDraft(text)
      // What waits is being changed again.
      waiting.current = null
      // Now, not when the field is left: a click on a button below misses when the button moves up.
      setRefused(null)
    },
    commit: (text: string, save: Save) => {
      const value = text.trim()
      if (sending.current) {
        waiting.current = { value, save, choice: choices.current }
        return
      }
      setRefused(null)
      if (value === saved.trim()) {
        setDraft(null)
        return
      }
      sending.current = true
      track(run(value, save))
    },
    /** A value is on its way, so what is stored can be another one than what is shown as saved. */
    isSending: () => sending.current,
    /** Shows what is stored again. What waits is still saved. */
    forget,
    /** The same, and what waits is not saved any more. */
    drop: () => {
      waiting.current = null
      forget()
    },
  }
}

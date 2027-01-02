import { useEffect, useState } from 'react'

/** Asks again and again while the page is shown. A page that was away, or is new, is right at once this way. */
export function usePoll<T>(ask: () => Promise<T>, everyMs: number): [T | null, () => Promise<void>] {
  const [value, setValue] = useState<T | null>(null)
  useEffect(() => {
    let over = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const next = async () => {
      if (!document.hidden) {
        const answer = await ask().catch(() => null)
        // The cleanup below can have run while the answer was on its way.
        if (over) return
        if (answer !== null) setValue(answer)
      }
      timer = setTimeout(() => void next(), everyMs)
    }
    void next()
    return () => {
      over = true
      clearTimeout(timer)
    }
  }, [ask, everyMs])
  return [value, async () => setValue(await ask())]
}

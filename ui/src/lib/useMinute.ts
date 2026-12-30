import { useEffect, useState } from 'react'

/** Now, renewed as each minute begins. */
export function useMinute(): Date {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const timer = window.setTimeout(() => setNow(new Date()), 60_000 - (Date.now() % 60_000) + 50)
    return () => window.clearTimeout(timer)
  }, [now])
  return now
}

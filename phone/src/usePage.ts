import { useEffect, useState } from 'react'

/** The page is in the address, so that Android's back button works. Empty is the start screen. */
export function usePage(): string {
  const [page, setPage] = useState(() => location.hash.slice(2))
  useEffect(() => {
    const read = () => {
      setPage(location.hash.slice(2))
      window.scrollTo(0, 0)
    }
    window.addEventListener('hashchange', read)
    return () => window.removeEventListener('hashchange', read)
  }, [])
  return page
}

/** Back to the start screen. It takes the page's own step in the history away, so that back doesn't return to it. */
export const goHome = () => history.back()

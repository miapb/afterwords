import type { UseQueryResult } from '@tanstack/react-query'
import { errorText } from '../api/errors'
import { cx } from '../lib/cx'
import { useFocusAfter } from '../lib/useFocusAfter'
import { Button } from './Button'
import styles from './States.module.css'

interface Props {
  /** The start of the sentence, such as "The tags". */
  what: string
  query: UseQueryResult
  /** Where the keyboard goes on once it is loaded and "Try again" is gone; stays the same between renders. */
  focusNext: () => void
  className?: string
}

/** One line in the place of what did not load; nothing once it is there. For a page or a large part, see ErrorState. */
export function NotLoaded({ what, query, focusNext, className }: Props) {
  const place = useFocusAfter(focusNext)
  // The count stays while it tries again, and so does the button.
  if (query.data !== undefined || query.errorUpdateCount === 0) return null
  return (
    <div ref={place} className={cx(styles.notLoaded, className)}>
      {/* A line of its own each time, so that a screen reader says it again. */}
      <p key={query.errorUpdateCount} role="alert" title={query.error ? errorText(query.error) : undefined}>
        {what} could not be loaded.
      </p>
      <Button size="sm" variant="accent" busy={query.isFetching} onClick={() => void query.refetch()}>
        {query.isFetching ? 'Trying…' : 'Try again'}
      </Button>
    </div>
  )
}

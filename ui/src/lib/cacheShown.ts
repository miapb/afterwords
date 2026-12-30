/**
 * Waits until the page has what was just put in the query cache: it is told in a later task. A draft dropped
 * before that shows the older text for a moment, which moves the cursor to the end.
 */
export const cacheShown = () => new Promise<void>((resolve) => setTimeout(resolve))

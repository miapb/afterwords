/** What the mock service of the running test does with its requests. src/test/setup.ts looks here. */
export const requests = {
  listens: () => false,
  /** Those that it has no answer for. */
  unanswered: [] as string[],
}

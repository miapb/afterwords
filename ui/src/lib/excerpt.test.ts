import { excerpt } from './excerpt'

describe('excerpt', () => {
  it.each([
    ['the first paragraph under the heading', '## Summary\n\nWe start in March.\nThe shop opens first.\n\nMore.', 'We start in March. The shop opens first.'],
    ['the first point of a list', '## Done\n\n- **Kari** finished the [plan](https://example.com)\n- Ola is ill', 'Kari finished the plan'],
    ['under a heading in bold', '**Summary**\n\nThe price of `v2` is *not* set.', 'The price of v2 is not set.'],
    ['names with an underscore as they are', 'We keep snake_case_names.', 'We keep snake_case_names.'],
    ['a task without its box', '- [ ] Call the bank', 'Call the bank'],
    ['a date for what it is', '## Sammendrag\n\n13. juni er ny dato for løpet.', '13. juni er ny dato for løpet.'],
    ['a date after a line break too', 'Der Start ist am\n13. Juni in Bergen.', 'Der Start ist am 13. Juni in Bergen.'],
    ['the first of numbered points', '1. Kari finished the plan\n2. Ola is ill', '1. Kari finished the plan'],
    ['under a numbered heading in bold', '1. **Summary**\n\nWe start in March.', 'We start in March.'],
    ['under a heading that is only a word', 'Sammendrag:\n\nVi starter i mars.', 'Vi starter i mars.'],
    ['under a numbered heading that is only a word', '1. Sammendrag:\n\nVi starter i mars.', 'Vi starter i mars.'],
    ['no more than fits, up to a whole word', `${'word '.repeat(60)}end.`, `${'word '.repeat(40).trim()}…`],
    ['nothing when there are only headings', '## Summary\n\n## Decisions\n', ''],
  ])('takes %s', (_, markdown, text) => {
    expect(excerpt(markdown)).toBe(text)
  })
})

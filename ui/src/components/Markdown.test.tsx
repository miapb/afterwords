import { render } from '@testing-library/react'
import { MarkdownView } from './Markdown'

const html = (text: string) => {
  const { container } = render(<MarkdownView text={text} />)
  return Array.from(container.querySelectorAll('li, p'), (el) => el.textContent.trim())
}
const numbered = (text: string) => render(<MarkdownView text={text} />).container.querySelectorAll('ol').length

describe('a list line that starts with a number', () => {
  it('keeps a date, a quarter or a year in its text, in any language', () => {
    const lines = ['4. januar: anleggsvegen legges om.', '17. mai: åpning.', '1. und 2. Juni: Schulung', '3. kvartal: ny avtale', '04. februar: møte', '2027.', 'An ordinary line.']
    const text = lines.map((line) => `- ${line}`).join('\n')
    expect(html(text)).toEqual(lines)
    expect(numbered(text)).toBe(0)
  })

  it('keeps what stands in the line and under it', () => {
    const { container } = render(<MarkdownView text={'- 4. januar: **stengt** veg\n  - fra kl. 8\n- 5. januar: åpen'} />)
    expect(container.querySelector('strong')).toHaveTextContent('stengt')
    expect(container.querySelectorAll('ol')).toHaveLength(0)
    expect(container.querySelector('li li')).toHaveTextContent('fra kl. 8')
    expect(container.querySelector('li')).toHaveTextContent(/^4\. januar: stengt veg/)
  })

  it('leaves a real numbered list numbered', () => {
    expect(numbered('1. First\n2. Second')).toBe(1)
    expect(numbered('- Steps:\n  1. First\n  2. Second')).toBe(1)
    expect(numbered('- Only one step:\n  1. First')).toBe(1)
    expect(numbered('- 1. First\n  2. Second')).toBe(1)
  })
})

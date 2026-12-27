import { render, screen } from '@testing-library/react'
import { MarkdownView } from './Markdown'

describe('MarkdownView', () => {
  it('renders headings, lists and tables', () => {
    render(<MarkdownView text={'## Decisions\n\n- Ship it\n\n| A | B |\n| - | - |\n| 1 | 2 |'} />)
    expect(screen.getByRole('heading', { name: 'Decisions' })).toBeInTheDocument()
    expect(screen.getByRole('listitem')).toHaveTextContent('Ship it')
    expect(screen.getByRole('table')).toBeInTheDocument()
  })

  it('never renders raw HTML from the text', () => {
    const { container } = render(
      <MarkdownView text={'Before <script>alert(1)</script> <img src=x onerror=alert(1)> <b>bold</b> after'} />,
    )
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
    expect(container).toHaveTextContent('Before')
  })

  it('shows links as text that cannot navigate', () => {
    const { container } = render(<MarkdownView text={'See [the plan](https://example.com/x) and javascript:alert(1)'} />)
    expect(container.querySelector('a')).toBeNull()
    expect(container).toHaveTextContent('See the plan (https://example.com/x) and')
  })

  it('does not load Markdown images', () => {
    const { container } = render(<MarkdownView text={'![chart](https://example.com/track.png)'} />)
    expect(container.querySelector('img')).toBeNull()
    expect(container).toHaveTextContent('[image: chart]')
  })
})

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

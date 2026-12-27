import type { ReactNode } from 'react'
import Markdown, { type Components, type Options } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { remarkNumberInText } from '../lib/numberInText'
import { matchSpans, type Phrase } from '../lib/search'
import styles from './Markdown.module.css'

// Summary text is model output from an untrusted transcript. Raw HTML is dropped by default
// (no rehype-raw), images would load from the network so they become text, and links are shown
// with their address as text but never navigate.
const components: Components = {
  a: ({ href, children }) => (
    <>
      <span className={styles.link}>{children}</span>
      {href && href !== textOf(children) && <span className={styles.href}> ({href})</span>}
    </>
  ),
  // The page title is the only h1.
  h1: ({ children }) => <h2>{children}</h2>,
  img: ({ alt }) => <span className={styles.image}>[image{alt ? `: ${alt}` : ''}]</span>,
}

function textOf(children: unknown): string | null {
  return typeof children === 'string' ? children : null
}

interface TextNode {
  type: 'text'
  value: string
}
interface ParentNode {
  type: string
  children?: HastNode[]
}
type HastNode = TextNode | (ParentNode & { tagName?: string; properties?: Record<string, unknown> })

function markParts(value: string, phrases: readonly Phrase[]): HastNode[] | null {
  const spans = matchSpans(value, phrases)
  if (spans.length === 0) return null
  const parts: HastNode[] = []
  let position = 0
  for (const [a, b] of spans) {
    if (a > position) parts.push({ type: 'text', value: value.slice(position, a) })
    parts.push({ type: 'element', tagName: 'mark', properties: {}, children: [{ type: 'text', value: value.slice(a, b) }] })
    position = b
  }
  if (position < value.length) parts.push({ type: 'text', value: value.slice(position) })
  return parts
}

/** Wraps the words a search matched in <mark>, as the service's index matches them. */
function markSearchWords(phrases: readonly Phrase[]) {
  const visit = (node: HastNode) => {
    if (!('children' in node) || !node.children) return
    node.children = node.children.flatMap((child) => {
      if ('value' in child) return markParts(child.value, phrases) ?? [child]
      visit(child)
      return [child]
    })
  }
  return () => (tree: HastNode) => visit(tree)
}

interface Props {
  text: string
  phrases?: readonly Phrase[]
  /** The language it is written in, for screen readers; null while it is not known. */
  language?: string | null
  /** Shows a piece of inline code another way, such as a file the text may point at; null keeps it as code. */
  inlineCode?: (code: string) => ReactNode | null
}

export function MarkdownView({ text, phrases = [], language, inlineCode }: Props) {
  const rehypePlugins: Options['rehypePlugins'] = phrases.length > 0 ? [markSearchWords(phrases)] : []
  const shown: Components = inlineCode
    ? {
        ...components,
        // A code block has a language class or a line break; only inline code is offered.
        code: ({ className, children }) => {
          const code = textOf(children)
          const other = code != null && !className && !code.includes('\n') ? inlineCode(code) : null
          return other ?? <code className={className}>{children}</code>
        },
      }
    : components
  return (
    <div lang={language ?? undefined} className={styles.prose}>
      <Markdown remarkPlugins={[remarkGfm, remarkNumberInText]} rehypePlugins={rehypePlugins} components={shown} skipHtml>
        {text}
      </Markdown>
    </div>
  )
}

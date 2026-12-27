/** The parts of a Markdown tree this needs; the tree itself comes from react-markdown. */
interface MdNode {
  type: string
  ordered?: boolean | null
  value?: string
  children?: MdNode[]
  position?: { start: { line: number; offset?: number }; end: { offset?: number } }
}

/**
 * A line such as "- 4. januar: the road closes" or "- 3. kvartal" starts with a number that belongs to its
 * words, but Markdown takes it for a numbered list inside the line. Such a line gets its text back as it was
 * written. A list of more than one number that starts there is a real one and stays.
 */
export function remarkNumberInText() {
  return (tree: unknown, file: { toString: () => string }) => {
    const source = file.toString()
    const visit = (node: MdNode) => {
      if (node.type === 'listItem') putBack(node, source)
      node.children?.forEach(visit)
    }
    visit(tree as MdNode)
  }
}

function putBack(item: MdNode, source: string) {
  const list = item.children?.[0]
  const inner = list?.children?.[0]
  if (!item.children || list?.type !== 'list' || !list.ordered || list.children?.length !== 1 || !inner) return
  if (list.position?.start.line !== item.position?.start.line) return
  const [first, ...rest] = inner.children ?? []
  if (first && first.type !== 'paragraph') return
  const number = source.slice(inner.position?.start.offset, first?.position?.start.offset ?? inner.position?.end.offset)
  const text: MdNode = { type: 'text', value: number }
  const paragraph: MdNode = first
    ? { ...first, children: [text, ...(first.children ?? [])] }
    : { type: 'paragraph', children: [text] }
  item.children.splice(0, 1, paragraph, ...rest)
}

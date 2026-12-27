import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const sources = import.meta.glob<string>(['/src/**/*.tsx', '!/src/**/*.test.*'], { query: '?raw', import: 'default', eager: true })

interface Found {
  file: string
  text: string
  variant: string
}

/** The words of a <Button>, also from both ends of a choice between two texts. */
const words = (node: ts.JsxElement, source: ts.SourceFile) => node.children.map((child) => child.getText(source)).join(' ')

/** Both, when it depends on something: `danger primary`. */
const variantOf = (node: ts.JsxElement, source: ts.SourceFile) => {
  const [, one, choice = ''] = /\bvariant=(?:"(\w+)"|\{([^}]*)\})/.exec(node.openingElement.getText(source)) ?? []
  return one ?? ([...choice.matchAll(/[?:] '(\w+)'/g)].map((m) => m[1]).join(' ') || 'secondary')
}

const FILLED = /^(primary|danger)( (primary|danger))*$/

/** For each group of buttons with a Cancel, the filled ones before it, then those from Cancel on, as they are shown. */
function groups(file: string, code: string): Found[][] {
  const source = ts.createSourceFile(file, code, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const buttons: { node: ts.JsxElement; found: Found }[] = []
  const visit = (node: ts.Node) => {
    if (ts.isJsxElement(node) && node.openingElement.tagName.getText(source) === 'Button')
      buttons.push({ node, found: { file, text: words(node, source), variant: variantOf(node, source) } })
    ts.forEachChild(node, visit)
  }
  visit(source)
  // A question that opens from the button has a group of its own.
  const isGroup = (at: ts.Node) => {
    if (ts.isJsxFragment(at) || ts.isSourceFile(at)) return true
    if (!ts.isJsxElement(at)) return false
    const { tagName } = at.openingElement
    return /^(div|form|fieldset)$/.test(tagName.getText(source)) && !at.openingElement.getText(source).includes('floating.anchor')
  }
  const groupOf = (node: ts.Node): ts.Node => {
    let at = node.parent
    while (!isGroup(at)) at = at.parent
    return at
  }
  return buttons
    .filter(({ found }) => /^\s*Cancel\s*$|'Cancel'/.test(found.text))
    .map(({ node }) => {
      const group = groupOf(node)
      return buttons.filter((other) => groupOf(other.node) === group && (other.node.pos >= node.pos || FILLED.test(other.found.variant))).map((other) => other.found)
    })
}

/** Leads to a window that asks first, so it is not filled itself. */
const ASKS_FIRST = ['/src/features/actionItems/ActionItemsPage.tsx: Delete']

describe('buttons beside Cancel', () => {
  const all = Object.entries(sources).flatMap(([file, code]) => groups(file, code))

  it('are found', () => {
    expect(all.length).toBeGreaterThan(20)
  })

  it('come after it: one filled button, the last one', () => {
    const wrong = all
      .filter((group) => !(group.length === 2 && FILLED.test(group[1]?.variant ?? '')))
      .map((group) => `${group[0]?.file ?? ''}: ${group.slice(1).map((button) => button.text.trim()).join(', ')}`)
    expect(wrong).toEqual(ASKS_FIRST)
  })
})

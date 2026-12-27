import { describe, expect, it } from 'vitest'
import css from './tokens.css?raw'

/** The custom properties of the block that starts with `selector`. */
function block(selector: string): Record<string, string> {
  const start = css.indexOf(`${selector} {`)
  if (start < 0) throw new Error(`no ${selector} in tokens.css`)
  const body = css.slice(start, css.indexOf('}', start))
  const tokens: Record<string, string> = {}
  for (const [, name = '', value = ''] of body.matchAll(/(--[\w-]+):\s*([^;]+);/g)) tokens[name] = value
  return tokens
}

const light = block(':root')
const themes = {
  light,
  dark: { ...light, ...block(":root[data-theme='dark']") },
  'dark from the system': { ...light, ...block(":root:not([data-theme='light'])") },
}

function luminance(hex: string) {
  const [r = 0, g = 0, b = 0] = [1, 3, 5].map((i) => {
    const value = parseInt(hex.slice(i, i + 2), 16) / 255
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function contrast(a: string, b: string) {
  const [low = 0, high = 0] = [luminance(a), luminance(b)].sort((x, y) => x - y)
  return (high + 0.05) / (low + 0.05)
}

const PAIRS = [
  ['--text', '--bg'],
  ['--muted', '--bg'],
  ['--muted', '--side'],
  ['--muted', '--surface-2'],
  ['--muted', '--field'],
  ['--muted', '--accent-tint'],
  ['--text', '--nav-on'],
  ['--text', '--highlight'],
  ['--accent-text', '--bg'],
  ['--accent-text', '--accent-tint'],
  ['--accent-text', '--highlight'],
  ['--on-accent', '--accent'],
  ['--on-accent', '--dock'],
  ['--on-text', '--on-bg'],
  ['--pill-text', '--pill-bg'],
  ['--warm-text', '--warm-tint'],
  ['--ok-text', '--ok-tint'],
  ['--danger-text', '--bg'],
  ['--on-accent', '--danger'],
  ['--text', '--field'],
] as const

describe.each(Object.entries(themes))('text contrast, %s', (_, tokens) => {
  it.each(PAIRS)('%s on %s is at least 4.5:1', (text, fill) => {
    expect(contrast(tokens[text] ?? '', tokens[fill] ?? '')).toBeGreaterThanOrEqual(4.5)
  })
})

it('gives small buttons and checkboxes room to be hit', () => {
  expect(Number.parseInt(light['--target'] ?? '')).toBeGreaterThanOrEqual(24)
})

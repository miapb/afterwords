import type { SearchHit } from '../api/types'

export const MAX_QUERY_CHARS = 200
export const MAX_TERMS = 12
/** Fewer letters than this give too many hits to be useful while typing. */
export const MIN_SEARCH_CHARS = 2
export const SEARCH_DEBOUNCE_MS = 250

export interface TextPart {
  text: string
  match: boolean
}

// Scripts written without spaces between words: Thai, Lao, Burmese, Khmer, Japanese and Chinese, with
// their vowel and tone marks. A word in them can stand anywhere in a sentence. Keep in step with
// service/src/meetingnotes/core/search.py.
const NO_SPACES =
  '\\u0e01-\\u0e3a\\u0e40-\\u0e4e\\u0e81-\\u0ece\\u0edc-\\u0edf\\u1000-\\u1049\\u1050-\\u109f\\u1780-\\u17d3' +
  '\\u3005-\\u3007\\u3041-\\u309f\\u30a1-\\u30fa\\u30fc-\\u30ff\\u3400-\\u4dbf\\u4e00-\\u9fff\\uf900-\\ufaff' +
  '\\uff66-\\uff9f\\u{20000}-\\u{3ffff}'
const HAS_NO_SPACES = new RegExp(`[${NO_SPACES}]`, 'u')
// Letters and digits, split as the service splits words.
const WORD = new RegExp(`[\\p{L}\\p{N}${NO_SPACES}]+`, 'gu')
const BETWEEN_WORDS = `(?:(?![${NO_SPACES}])[^\\p{L}\\p{N}])+`
const WORD_START = `(?:(?<=[${NO_SPACES}])|(?<![\\p{L}\\p{N}]))`
const WORD_REST = `(?:(?![${NO_SPACES}])[\\p{L}\\p{N}])*`

/** Finds a phrase anywhere in a text with sentences without spaces. Around a word in Latin letters, only a
 * character of these scripts counts as a space. Words hold only letters, digits and marks, so nothing in
 * them is read as part of the pattern. */
function anywhere(phrase: Phrase): RegExp {
  const parts = phrase.map((w) => (HAS_NO_SPACES.test(w) ? w : WORD_START + w))
  const end = HAS_NO_SPACES.test(phrase.at(-1) ?? '') ? '' : WORD_REST
  return new RegExp(parts.join(BETWEEN_WORDS) + end, 'giu')
}

export function wordsOf(text: string): string[] {
  return [...text.matchAll(WORD)].map((m) => m[0].toLowerCase())
}

/** Words that must stand together; the last one matches as the start of a word. */
export type Phrase = readonly string[]

/** The query as the service reads it: single words, and words in double quotes kept together. */
export function parsePhrases(query: string): Phrase[] {
  const text = query.slice(0, MAX_QUERY_CHARS)
  const pieces: [string, boolean][] = []
  let position = 0
  for (const quoted of text.matchAll(/"([^"]*)"?/g)) {
    pieces.push([text.slice(position, quoted.index), false], [quoted[1] ?? '', true])
    position = quoted.index + quoted[0].length
  }
  pieces.push([text.slice(position), false])
  const phrases: Phrase[] = []
  let count = 0
  for (const [piece, together] of pieces) {
    const found = wordsOf(piece)
    const groups = together && found.length > 0 ? [found] : found.map((w) => [w])
    for (const group of groups) {
      const kept = group.slice(0, MAX_TERMS - count)
      if (kept.length === 0) return phrases
      phrases.push(kept)
      count += kept.length
    }
  }
  return phrases
}

/** The words of a query that the service searches for. */
export function searchWords(query: string): string[] {
  return parsePhrases(query).flat()
}

/** True when the query has enough letters to send. */
export function canSearch(query: string): boolean {
  return searchWords(query).join('').length >= MIN_SEARCH_CHARS
}

/** Where the search matched: each phrase's words in a row, all exact but the last, which is a prefix.
 * In a text with sentences without spaces a phrase matches anywhere, and only its own words are marked. */
export function matchSpans(text: string, phrases: readonly Phrase[]): [number, number][] {
  if (HAS_NO_SPACES.test(text)) {
    return joined(
      phrases.flatMap((p) => [...text.matchAll(anywhere(p))].map((m): [number, number] => [m.index, m.index + m[0].length])),
    )
  }
  const found = [...text.matchAll(WORD)]
  const spans = found.map((m): [number, number] => [m.index, m.index + m[0].length])
  const lowered = found.map((m) => m[0].toLowerCase())
  const marked = new Set<number>()
  for (const phrase of phrases) {
    const last = phrase.length - 1
    for (let i = 0; i + phrase.length <= found.length; i++) {
      const hit = phrase.every((w, k) => (k === last ? lowered[i + k]?.startsWith(w) : lowered[i + k] === w))
      if (hit) phrase.forEach((_, k) => marked.add(i + k))
    }
  }
  return spans.filter((_, i) => marked.has(i))
}

/** In order, with those that overlap made one. */
function joined(spans: [number, number][]): [number, number][] {
  const result: [number, number][] = []
  for (const [a, b] of spans.sort((x, y) => x[0] - y[0])) {
    const last = result.at(-1)
    if (last && a < last[1]) last[1] = Math.max(last[1], b)
    else result.push([a, b])
  }
  return result
}

/** Splits text into parts, marking the words the service's index matched. */
export function markWords(text: string, phrases: readonly Phrase[]): TextPart[] {
  const parts: TextPart[] = []
  let position = 0
  for (const [a, b] of matchSpans(text, phrases)) {
    if (a > position) parts.push({ text: text.slice(position, a), match: false })
    parts.push({ text: text.slice(a, b), match: true })
    position = b
  }
  if (position < text.length) parts.push({ text: text.slice(position), match: false })
  return parts
}

/** 'comparison' is the comparison view and 'decisions' the decisions tab; no hit opens them, but the address can. */
export type HitTab = 'summary' | 'transcript' | 'notes' | 'others' | 'combined' | 'comparison' | 'ask' | 'decisions'

/** Where a hit opens: the part, and the transcript line or the added note it points at. */
export interface HitFocus {
  tab: HitTab
  line: number | null
}

export function hitFocus(hit: SearchHit): HitFocus {
  switch (hit.source) {
    case 'transcript':
      return { tab: 'transcript', line: hit.segment_id }
    case 'note':
      return { tab: 'notes', line: null }
    case 'other_note':
      return { tab: 'others', line: hit.note_id ?? null }
    case 'combined':
      return { tab: 'combined', line: null }
    case 'summary':
      return { tab: 'summary', line: null }
  }
}

export function sourceLabel(hit: SearchHit): string {
  switch (hit.source) {
    case 'transcript':
      return 'Transcript'
    case 'summary':
      return 'Summary'
    case 'note':
      return 'Your notes'
    case 'other_note':
      return hit.author ? `${hit.author}'s notes` : 'Notes from others'
    case 'combined':
      return 'Combined summary'
  }
}

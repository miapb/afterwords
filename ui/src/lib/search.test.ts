import type { SearchHit } from '../api/types'
import { canSearch, hitFocus, markWords, parsePhrases, searchWords, sourceLabel } from './search'

const hit = (partial: Partial<SearchHit>): SearchHit => ({
  source: 'transcript',
  snippet: [],
  segment_id: null,
  start_ms: null,
  speaker: null,
  ...partial,
})

describe('searchWords', () => {
  it('keeps letters and digits, lower case, Norwegian letters as they are', () => {
    expect(searchWords('Ørsta, ØYA og "år 2026"!')).toEqual(['ørsta', 'øya', 'og', 'år', '2026'])
  })

  it('drops operators and punctuation as words of their own only', () => {
    expect(searchWords('text:øya* AND (NEAR')).toEqual(['text', 'øya', 'and', 'near'])
    expect(searchWords('*** :: () 🎉')).toEqual([])
  })

  it('reads only as much as the service does', () => {
    expect(searchWords('ord '.repeat(100))).toHaveLength(12)
  })
})

describe('parsePhrases', () => {
  it('keeps quoted words together, an open quote running to the end', () => {
    expect(parsePhrases('tak "nytt Tak" på "øya i')).toEqual([['tak'], ['nytt', 'tak'], ['på'], ['øya', 'i']])
    expect(parsePhrases('"" "*"')).toEqual([])
  })

  it('counts 12 words, not 12 phrases, cutting the phrase that crosses the limit', () => {
    const query = `${'a '.repeat(10)}"b c d" e`
    expect(parsePhrases(query)).toEqual([...Array.from({ length: 10 }, () => ['a']), ['b', 'c']])
    expect(searchWords(`"${'ord '.repeat(20)}"`)).toHaveLength(12)
  })
})

describe('canSearch', () => {
  it('needs two letters', () => {
    expect(canSearch('')).toBe(false)
    expect(canSearch('  ø ')).toBe(false)
    expect(canSearch('"*"')).toBe(false)
    expect(canSearch('øy')).toBe(true)
    expect(canSearch('a b')).toBe(true)
  })
})

describe('markWords', () => {
  it('finds a word in the middle of a sentence without spaces, and marks only that word', () => {
    const marked = (text: string, query: string) =>
      markWords(text, parsePhrases(query)).filter((p) => p.match).map((p) => p.text)
    expect(marked('来週の予算会議で決めます', '予算')).toEqual(['予算'])
    expect(marked('我们下周讨论仓库的预算', '仓库')).toEqual(['仓库'])
    expect(marked('เราจะคุยเรื่องงบประมาณในการประชุม', 'ประชุม')).toEqual(['ประชุม'])
    expect(marked('予算会議と新しいbudgetの話', '予算会 会議 BUDGETの')).toEqual(['予算会議', 'budgetの'])
    expect(marked('予算 会議の話、予算の会議', '"予算 会議"')).toEqual(['予算 会議'])
    expect(marked('予算 - 会議', '"予算 会議"')).toEqual(['予算 - 会議'])
    expect(marked('กิข ก ข', '"ก ข"')).toEqual(['ก ข'])
    expect(marked('来週はＡ社と話す', 'Ａ社')).toEqual(['Ａ社'])
    expect(marked('예산회의', '회의')).toEqual([])
  })

  it('marks a Latin word or a number inside such a sentence, but not inside another Latin word', () => {
    const marked = (text: string, query: string) =>
      markWords(text, parsePhrases(query)).filter((p) => p.match).map((p) => p.text)
    expect(marked('来週のZoom会議は2026年です', 'zoo 2026')).toEqual(['Zoom', '2026'])
    expect(marked('ประชุมทางZoomวันนี้', 'zoom')).toEqual(['Zoom'])
    expect(marked('来週のZoom会議', 'oom')).toEqual([])
    expect(marked('来週のZoom Rooms会議', '"zoom ro"')).toEqual(['Zoom Rooms'])
  })

  it('marks words that start with a term, whatever the case', () => {
    expect(markWords('Til Ørsta og øya, ikke oya.', [['ørst'], ['øya']])).toEqual([
      { text: 'Til ', match: false },
      { text: 'Ørsta', match: true },
      { text: ' og ', match: false },
      { text: 'øya', match: true },
      { text: ', ikke oya.', match: false },
    ])
  })

  it('leaves text without a match whole', () => {
    expect(markWords('ingen treff', [['oya']])).toEqual([{ text: 'ingen treff', match: false }])
    expect(markWords('', [['x']])).toEqual([])
  })

  it('follows the phrase rule of the index: words in a row, only the last one a prefix', () => {
    const marked = (text: string, query: string) =>
      markWords(text, parsePhrases(query)).filter((p) => p.match).map((p) => p.text)
    expect(marked('Nytte tak, nytt taket, nytt bord', '"nytt ta"')).toEqual(['nytt', 'taket'])
    expect(marked('Nytte tak, nytt taket', 'nytt ta')).toEqual(['Nytte', 'tak', 'nytt', 'taket'])
    expect(marked('tak nytt', '"nytt tak"')).toEqual([])
  })
})

describe('hitFocus', () => {
  it('opens transcript hits at their line and the others on their tab', () => {
    expect(hitFocus(hit({ segment_id: 41, start_ms: 3000 }))).toEqual({ tab: 'transcript', line: 41 })
    expect(hitFocus(hit({ source: 'note' }))).toEqual({ tab: 'notes', line: null })
    expect(hitFocus(hit({ source: 'summary' }))).toEqual({ tab: 'summary', line: null })
  })

  it('opens notes from others at the note and combined summary at their section', () => {
    expect(hitFocus(hit({ source: 'other_note', note_id: 7, author: 'Colleague A' }))).toEqual({ tab: 'others', line: 7 })
    expect(hitFocus(hit({ source: 'combined', comparison_id: 2 }))).toEqual({ tab: 'combined', line: null })
  })
})

describe('sourceLabel', () => {
  it('names whose notes a hit is in', () => {
    expect(sourceLabel(hit({ source: 'other_note', note_id: 7, author: 'Colleague A' }))).toBe("Colleague A's notes")
    expect(sourceLabel(hit({ source: 'other_note', note_id: 7 }))).toBe('Notes from others')
    expect(sourceLabel(hit({ source: 'combined', comparison_id: 2 }))).toBe('Combined summary')
  })
})

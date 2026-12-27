import { formatClock, formatDateTime, formatLength, formatPercent, formatTime, languageName, tagText } from './format'

describe('formatClock', () => {
  it('shows minutes and seconds, and hours when there are any', () => {
    expect(formatClock(0)).toBe('0:00')
    expect(formatClock(4_700)).toBe('0:04')
    expect(formatClock(12 * 60_000 + 30_000)).toBe('12:30')
    expect(formatClock(3_600_000 + 2 * 60_000 + 9_000)).toBe('1:02:09')
  })

  it('never goes negative', () => {
    expect(formatClock(-5000)).toBe('0:00')
  })
})

describe('formatLength', () => {
  it('rounds to minutes', () => {
    expect(formatLength(20_000)).toBe('under 1 min')
    expect(formatLength(42 * 60_000 + 10_000)).toBe('42 min')
    expect(formatLength(65 * 60_000)).toBe('1 h 05 min')
  })

  it('is empty when the length is unknown', () => {
    expect(formatLength(null)).toBe('')
    expect(formatLength(undefined)).toBe('')
  })
})

describe('formatPercent', () => {
  it('clamps to 0 to 100', () => {
    expect(formatPercent(0.404)).toBe('40%')
    expect(formatPercent(1.3)).toBe('100%')
    expect(formatPercent(-1)).toBe('0%')
  })
})

describe('tagText', () => {
  it('names up to two tags and counts the rest', () => {
    expect(tagText([])).toBe('')
    expect(tagText([{ name: 'Team' }, { name: 'Design' }])).toBe('Team, Design')
    expect(tagText([{ name: 'Team' }, { name: 'Design' }, { name: 'Vendor' }, { name: 'Drift' }])).toBe('Team, Design +2')
  })
})

describe('formatTime', () => {
  const morning = new Date(2026, 2, 3, 9, 5)
  it.each([
    ['en-US', /^9:05\sAM$/],
    ['en-GB', /^09:05$/],
    ['nb-NO', /^09:05$/],
  ])('writes the time as %s does, the same way as beside a date', (locale, expected) => {
    expect(formatTime(morning, locale)).toMatch(expected)
    expect(formatDateTime(morning, locale)).toContain(formatTime(morning, locale))
  })
})

describe('languageName', () => {
  it.each([
    ['no', 'Norwegian'],
    ['nb', 'Norwegian'],
    ['nn', 'Norwegian'],
    ['en', 'English'],
    ['sv', 'Swedish'],
    ['da', 'Danish'],
    ['is', 'Icelandic'],
    ['haw', 'Hawaiian'],
    ['yue', 'Cantonese'],
    ['jw', 'Javanese'],
  ])('writes %s as %s', (code, name) => {
    expect(languageName(code)).toBe(name)
  })

  it('shows a code without a name as it is', () => {
    expect(languageName('qqq')).toBe('qqq')
    expect(languageName('not a code')).toBe('not a code')
  })
})

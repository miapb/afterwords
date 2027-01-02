import type { PurposeUsage, UsageTotals } from '../api/types'
import { averageText, costText, countedText, leftOutText, moneyText, periods, shortCostText, tokensText, usedText } from './usage'

const totals = (fields: Partial<UsageTotals> = {}): UsageTotals => ({
  answers: 1,
  input_tokens: 1000,
  output_tokens: 200,
  cost_usd: 0,
  estimated: 0,
  reported: 0,
  local: 0,
  unpriced: 0,
  uncounted: 0,
  audio_ms: 0,
  ...fields,
})

const purpose = (fields: Partial<PurposeUsage>): PurposeUsage => ({ ...totals(fields), purpose: 'summary', runs: 1, ...fields })

describe('cost in words', () => {
  it('shows dollars and cents, and never a used amount as nothing', () => {
    expect(moneyText(1234.5)).toBe('$1,234.50')
    expect(moneyText(0.004)).toBe('under $0.01')
    expect(moneyText(0)).toBe('$0.00')
  })

  it('says "About" only when some of it is an estimate', () => {
    expect(costText(totals({ cost_usd: 0.07, estimated: 1 }))).toBe('About $0.07')
    expect(costText(totals({ cost_usd: 0.07, reported: 1 }))).toBe('$0.07')
    expect(costText(totals({ cost_usd: 0.07, reported: 1, estimated: 1 }))).toBe('About $0.07')
    expect(costText(totals({ cost_usd: 0.001, estimated: 1 }))).toBe('Under $0.01')
  })

  it('never shows an unknown price as free', () => {
    expect(costText(totals({ unpriced: 1 }))).toBe('Price not known')
    expect(costText(totals({ unpriced: 1, local: 3 }))).toBe('Price not known')
    expect(costText(totals({ local: 1 }))).toBe('No charge')
    expect(costText(totals({ answers: 0 }))).toBe('$0.00')
  })

  it('says what the amount leaves out', () => {
    expect(leftOutText(totals({ estimated: 2, unpriced: 1 }))).toMatch(/^1 request has no known price/)
    expect(leftOutText(totals({ estimated: 2, unpriced: 3 }))).toMatch(/^3 requests have no known price/)
    expect(leftOutText(totals({ estimated: 2 }))).toBeNull()
    expect(leftOutText(totals({ unpriced: 3 }))).toBeNull()
  })

  it('shows tokens on the button when there is no amount', () => {
    expect(shortCostText(totals({ local: 1 }))).toBe('1,200 tokens')
    expect(shortCostText(totals({ unpriced: 1 }))).toBe('1,200 tokens')
    expect(shortCostText(totals({ cost_usd: 0.07, estimated: 1 }))).toBe('About $0.07')
    expect(shortCostText(totals({ unpriced: 1, uncounted: 1, input_tokens: 0, output_tokens: 0 }))).toBe('Price not known')
  })

  it('does not take missing counts for no tokens', () => {
    expect(tokensText(totals({ uncounted: 1, input_tokens: 0, output_tokens: 0 }))).toBe('Tokens not known')
    expect(tokensText(totals({ answers: 0, input_tokens: 0, output_tokens: 0 }))).toBe('0 tokens')
  })

  it('shows the count a service gave beside the one it did not', () => {
    const half = totals({ uncounted: 1, input_tokens: 0, output_tokens: 90 })
    expect([countedText(half, half.input_tokens), countedText(half, half.output_tokens)]).toEqual(['Not known', '90'])
  })

  it('gives an average only when every price is known', () => {
    expect(averageText(purpose({ runs: 4, cost_usd: 0.4, estimated: 9 }))).toBe('About $0.10')
    expect(averageText(purpose({ runs: 4, cost_usd: 0.4, estimated: 9, unpriced: 1 }))).toBeNull()
    expect(averageText(purpose({ runs: 4, local: 4 }))).toBeNull()
  })
})

describe('periods', () => {
  it('go by the calendar month and year, also in January', () => {
    const [month, last, year, all] = periods(new Date(2027, 0, 15, 13, 5))
    expect([month.since, month.until]).toEqual([new Date(2027, 0, 1), null])
    expect([last?.since, last?.until]).toEqual([new Date(2026, 11, 1), new Date(2027, 0, 1)])
    expect([year?.since, year?.until]).toEqual([new Date(2027, 0, 1), null])
    expect([all?.since, all?.until]).toEqual([null, null])
  })
})

it.each([
  [totals({ audio_ms: 20_000, input_tokens: 0, output_tokens: 0 }), '1 min of sound'],
  [totals({ audio_ms: 90 * 60_000 }), '1,200 tokens and 1 h 30 min of sound'],
  [totals(), '1,200 tokens'],
])('says how much sound was sent', (used, text) => {
  expect(usedText(used)).toBe(text)
})

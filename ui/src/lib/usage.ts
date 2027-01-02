import type { PurposeUsage, UsageTotals } from '../api/types'

// The app's text is English, so its amounts are too, whatever the PC's own number format is.
const MONEY = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })
const WHOLE = new Intl.NumberFormat('en-US')

/** US dollars: "$1.20", and "under $0.01" for what would round to nothing or a cent. */
export function moneyText(dollars: number): string {
  return dollars > 0 && dollars < 0.01 ? 'under $0.01' : MONEY.format(dollars)
}

export const countText = (n: number): string => WHOLE.format(n)

/** One of the token counts. A service that never gave it would else show as nothing sent or written. */
export const countedText = (t: UsageTotals, n: number): string => (n === 0 && t.answers > 0 && t.uncounted === t.answers ? 'Not known' : countText(n))

export const tokens = (t: UsageTotals): number => t.input_tokens + t.output_tokens

/** How much sound was sent to be turned into text: "42 min". */
export function soundText(t: UsageTotals): string {
  const minutes = Math.max(1, Math.round(t.audio_ms / 60_000))
  const hours = Math.floor(minutes / 60)
  return hours > 0 ? `${countText(hours)} h ${minutes % 60} min` : `${minutes} min`
}

/** An older service does not count sound. */
export const hasSound = (t: UsageTotals): boolean => ((t.audio_ms as number | undefined) ?? 0) > 0

/** All that was used: tokens, sound or both. */
export function usedText(t: UsageTotals): string {
  if (!hasSound(t)) return tokensText(t)
  const sound = `${soundText(t)} of sound`
  return tokens(t) > 0 ? `${tokensText(t)} and ${sound}` : sound
}

export function tokensText(t: UsageTotals): string {
  // Nothing was counted, which is not the same as nothing was used.
  if (t.answers > 0 && t.uncounted === t.answers && tokens(t) === 0) return 'Tokens not known'
  const n = tokens(t)
  return n === 1 ? '1 token' : `${countText(n)} tokens`
}

const priced = (t: UsageTotals): number => t.estimated + t.reported

/** What a period or a summary cost, in words. An amount from the app's own price list is "About". */
export function costText(t: UsageTotals): string {
  if (priced(t) > 0) {
    const money = moneyText(t.cost_usd)
    if (t.estimated > 0 && !money.startsWith('under')) return `About ${money}`
    return money.charAt(0).toUpperCase() + money.slice(1)
  }
  if (t.unpriced > 0) return 'Price not known'
  if (t.local > 0) return 'No charge'
  return MONEY.format(0)
}

/** For a small button: the cost, or the tokens when there is no amount to show. */
export function shortCostText(t: UsageTotals): string {
  return priced(t) === 0 && tokens(t) > 0 ? tokensText(t) : costText(t)
}

/** What the amount leaves out, when it is not all of it; null when it is, or when there is no amount. */
export function leftOutText(t: UsageTotals): string | null {
  if (t.unpriced === 0 || priced(t) === 0) return null
  return t.unpriced === 1
    ? '1 request has no known price and is not in the amount.'
    : `${countText(t.unpriced)} requests have no known price and are not in the amount.`
}

export type PeriodId = 'month' | 'last_month' | 'year' | 'all'

export interface Period {
  id: PeriodId
  label: string
  /** Inclusive; null has no start. */
  since: Date | null
  /** Exclusive; null has no end. */
  until: Date | null
}

/** Calendar periods in the PC's own time zone, as the services' bills go by month. */
export function periods(today: Date): [Period, ...Period[]] {
  const y = today.getFullYear()
  const m = today.getMonth()
  return [
    { id: 'month', label: 'This month', since: new Date(y, m, 1), until: null },
    { id: 'last_month', label: 'Last month', since: new Date(y, m - 1, 1), until: new Date(y, m, 1) },
    { id: 'year', label: 'This year', since: new Date(y, 0, 1), until: null },
    { id: 'all', label: 'In all', since: null, until: null },
  ]
}

export const PURPOSE_NAMES: Record<PurposeUsage['purpose'], string> = {
  summary: 'Summaries',
  compare: 'Combined summaries',
  ask: 'Questions',
  code_insights: 'Code insights',
  transcription: 'Transcription',
}

/** What one of them cost on average; null when some have no known price, or none has one. */
export function averageText(t: PurposeUsage): string | null {
  if (t.unpriced > 0 || priced(t) === 0 || t.runs === 0) return null
  return costText({ ...t, cost_usd: t.cost_usd / t.runs })
}

import type { WhereSaid } from '../api/types'
import { doubtsOf, saidPlaces } from './whereSaid'

const MIN = 60_000
const line = (segment_id: number, start_ms: number) => ({ segment_id, start_ms, speaker: 'Nora', text: 'Yes.' })
const said = (starts: number[], doubts: WhereSaid['doubts'] = []): WhereSaid => ({ lines: starts.map((ms, i) => line(i, ms)), doubts })
const starts = (where: WhereSaid | null | undefined) => saidPlaces(where).map((p) => p.start_ms)

test('lines close together are one place, and three places are enough', () => {
  expect(starts(said([1 * MIN, 1.5 * MIN, 2.4 * MIN, 9 * MIN]))).toEqual([1 * MIN, 9 * MIN])
  expect(starts(said([0, 5 * MIN, 10 * MIN, 15 * MIN]))).toEqual([0, 5 * MIN, 10 * MIN])
})

test('an item nobody looked for has no place and nothing to check', () => {
  expect(saidPlaces(null)).toEqual([])
  expect(saidPlaces(undefined)).toEqual([])
  expect(doubtsOf('task', null)).toEqual([])
  expect(doubtsOf('task', said([MIN]))).toEqual([])
})

test('a doubt says what to check and why', () => {
  const told = (about: 'task' | 'decision', ...doubts: WhereSaid['doubts']) => doubtsOf(about, said([MIN], doubts)).map((d) => `${d.check}: ${d.why}`)
  expect(told('task', { kind: 'not_found', what: null })).toEqual(['Check the task: it was not found in the transcript.'])
  expect(told('decision', { kind: 'not_found', what: null })).toEqual(['Check the decision: it was not found in the transcript.'])
  expect(told('task', { kind: 'owner', what: 'Nora' }, { kind: 'date', what: 'Friday' })).toEqual([
    'Check the person: Nora neither speaks nor is named there.',
    'Check the date: “Friday” was not said there.',
  ])
  expect(told('task', { kind: 'owner', what: 'me' })).toEqual(['Check the person: you neither speak nor are named there.'])
  expect(told('decision', { kind: 'amount', what: '42 000' })).toEqual(['Check the number: “42 000” was not said in the meeting.'])
})

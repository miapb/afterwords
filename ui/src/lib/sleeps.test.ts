import { describe, expect, it } from 'vitest'
import { sleptHere, sleptText } from './sleeps'

const at = (day: number, h: number, min: number) => new Date(2026, 2, day, h, min).toISOString()
const sleep = (from: string, to: string) => ({ started_at: from, ended_at: to, at_ms: 0 })
const short = sleep(at(2, 9, 12), at(2, 9, 31))

describe('what is said about a PC that slept', () => {
  it('names the time once for one sleep and for two', () => {
    expect(sleptText([short], true, 'en-GB')).toBe('The PC slept from 09:12 to 09:31, so that part was not recorded.')
    expect(sleptText([short, sleep(at(2, 9, 40), at(2, 9, 45))], true, 'en-GB')).toBe(
      'The PC slept from 09:12 to 09:31 and from 09:40 to 09:45, so those parts were not recorded.',
    )
  })

  it('counts more of them', () => {
    expect(sleptText([short, short, short], true, 'en-GB')).toBe(
      'The PC slept 3 times, so those parts were not recorded. The transcript shows where.',
    )
  })

  it('does not point to a transcript that is not there', () => {
    expect(sleptText([short, short, short], false)).toBe('The PC slept 3 times, so those parts were not recorded.')
  })

  it('says the half of the day once, unless it changes', () => {
    const spaces = (text: string) => text.replace(/\s/g, ' ')
    expect(spaces(sleptText([short], true, 'en-US'))).toBe('The PC slept from 9:12 to 9:31 AM, so that part was not recorded.')
    expect(spaces(sleptText([sleep(at(2, 11, 50), at(2, 12, 10))], true, 'en-US'))).toContain('from 11:50 AM to 12:10 PM')
  })

  it('names the day when it is another one', () => {
    const night = sleep(at(2, 17, 5), at(3, 8, 2))
    expect(sleptText([night], true, 'en-GB')).toBe('The PC slept from 17:05 to 3 Mar 2026, 08:02, so that part was not recorded.')
    expect(sleptHere(night, 'en-GB')).toMatch(/2.*17:05.*3.*08:02\. Not recorded\.$/)
  })

  it('is short in the transcript', () => {
    expect(sleptHere(short, 'en-GB')).toMatch(/^The PC slept 09:12\s?–\s?09:31\. Not recorded\.$/)
  })
})

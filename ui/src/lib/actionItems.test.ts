import type { ActionItem, KnownPerson } from '../api/types'
import { dueGroup, dueHint, filterItems, formatDay, groupItems, hintMeaning, isOverdue, linesIn, meetingsOf, NO_OWNER, openCount, ownersOf, ownerWithout, peoplePicker, setDate, UNNAMED_VOICES, withoutLines } from './actionItems'

const item = (fields: Partial<ActionItem> & { id: number }): ActionItem => ({
  meeting_id: 1,
  position: 0,
  task: `Task ${fields.id}`,
  owner: null,
  due_text: null,
  due_date: null,
  due_approximate: false,
  done: false,
  done_at: null,
  source: 'summary',
  summary_id: 1,
  edited: false,
  owners: fields.owner ? [fields.owner] : [],
  owner_is_participant: false,
  in_summary: true,
  created_at: '2026-12-01T09:00:00Z',
  updated_at: '2026-12-01T09:00:00Z',
  meeting_title: 'Weekly sync',
  meeting_started_at: '2026-12-01T09:00:00Z',
  meeting_space: 'work',
  meeting_language: null,
  ...fields,
})

// A Wednesday.
const TODAY = new Date(2026, 11, 2, 15, 0)

describe('action item groups', () => {
  it('puts a due day in the past, this week up to Sunday, or later', () => {
    expect(dueGroup(item({ id: 1, due_date: '2026-12-01' }), TODAY)).toBe('overdue')
    expect(dueGroup(item({ id: 1, due_date: '2026-12-02' }), TODAY)).toBe('week')
    expect(dueGroup(item({ id: 1, due_date: '2026-12-06' }), TODAY)).toBe('week')
    expect(dueGroup(item({ id: 1, due_date: '2026-12-07' }), TODAY)).toBe('later')
    expect(dueGroup(item({ id: 1, due_text: 'soon' }), TODAY)).toBe('none')
    // On a Sunday the week ends today.
    expect(dueGroup(item({ id: 1, due_date: '2026-12-07' }), new Date(2026, 11, 6))).toBe('later')
  })

  it('lists a day worked out from the words until it has passed, and never as overdue', () => {
    const said = (id: number, due_text: string, due_date: string | null) => item({ id, due_text, due_date, due_approximate: due_date != null })
    const friday = said(1, 'Friday', '2026-12-04')
    const nextWeek = said(2, 'next week', '2026-12-11')
    const thursday = item({ id: 3, due_date: '2026-12-03' })
    const soon = said(4, 'soon', null)
    const on = (day: number) => groupItems([soon, nextWeek, friday, thursday], new Date(2026, 11, day)).map((g) => [g.key, g.items.map((i) => i.id)])
    expect(on(2)).toEqual([['week', [3, 1]], ['later', [2]], ['none', [4]]])
    expect(on(4)).toEqual([['overdue', [3]], ['week', [1]], ['later', [2]], ['none', [4]]])
    // The day after, and once next week has come.
    expect(dueGroup(friday, new Date(2026, 11, 5))).toBe('none')
    expect(isOverdue(friday, new Date(2026, 11, 5))).toBe(false)
    expect(dueGroup(nextWeek, new Date(2026, 11, 7))).toBe('week')
    expect(hintMeaning(friday, TODAY, 'en-US')).toBe('Said in the meeting: Friday. Taken to mean Fri, Dec 4')
    expect(hintMeaning(soon, TODAY)).toBe('Said in the meeting: soon')
    expect(hintMeaning(thursday, TODAY)).toBeNull()
  })

  it('orders open groups by due and done items latest first, leaving empty groups out', () => {
    const items = [
      item({ id: 1, due_date: '2026-12-05' }),
      item({ id: 2, due_date: '2026-12-03' }),
      item({ id: 3, done: true, done_at: '2026-11-20T10:00:00Z' }),
      item({ id: 4, done: true, done_at: '2026-11-30T10:00:00Z' }),
      item({ id: 5 }),
    ]
    const groups = groupItems(items, TODAY)
    expect(groups.map((g) => [g.key, g.items.map((i) => i.id)])).toEqual([
      ['week', [2, 1]],
      ['none', [5]],
      ['done', [4, 3]],
    ])
  })

  it('keeps a tick made on the page where the list shows it', () => {
    const items = [item({ id: 1, done: true }), item({ id: 2 })]
    const doneAs = new Map([[1, false]])
    expect(groupItems(items, TODAY, doneAs).map((g) => g.key)).toEqual(['none'])
    expect(filterItems(items, 'open', null, doneAs).map((i) => i.id)).toEqual([1, 2])
    expect(filterItems(items, 'done', null).map((i) => i.id)).toEqual([1])
  })

  it('filters by owner whatever the case, or by no owner', () => {
    const items = [item({ id: 1, owner: 'me' }), item({ id: 2, owner: 'Me ' }), item({ id: 3 }), item({ id: 4, owner: 'Speaker 1', done: true })]
    expect(ownersOf(items)).toEqual(['me'])
    expect(filterItems(items, 'all', 'ME').map((i) => i.id)).toEqual([1, 2])
    expect(filterItems(items, 'all', NO_OWNER).map((i) => i.id)).toEqual([3])
    expect(filterItems(items, 'all', UNNAMED_VOICES).map((i) => i.id)).toEqual([4])
    expect(openCount(items)).toBe(3)
    expect(openCount(undefined)).toBe(0)
  })
})

describe('several owners', () => {
  const shared = item({ id: 1, owner: 'Ola og Kari', owners: ['Ola', 'Kari'] })

  it('counts an item for each of the people who share it', () => {
    const items = [shared, item({ id: 2, owner: 'Kari' }), item({ id: 3 })]
    expect(ownersOf(items)).toEqual(['Kari', 'Ola'])
    expect(filterItems(items, 'all', 'kari').map((i) => i.id)).toEqual([1, 2])
    expect(filterItems(items, 'all', 'Ola').map((i) => i.id)).toEqual([1])
    expect(filterItems(items, 'all', NO_OWNER).map((i) => i.id)).toEqual([3])
  })

  it('keeps the others when one is renamed or taken off', () => {
    expect(ownerWithout(shared, 'ola', 'Nora')).toBe('Nora, Kari')
    expect(ownerWithout(shared, 'Ola', 'Kari')).toBe('Kari')
    expect(ownerWithout(shared, 'Ola', null)).toBe('Kari')
    expect(ownerWithout(item({ id: 2, owner: 'Kari' }), 'Kari', null)).toBeNull()
  })

  it('knows the person who recorded and unnamed voices in every language of the summaries', () => {
    const mine = ['me', 'jeg', 'jag', 'mig', 'ich', 'mich'].map((owner, id) => item({ id, owner }))
    expect(ownersOf(mine)).toHaveLength(mine.length)
    const voices = ['others', 'andre', 'andra', 'andere', 'övriga', 'Speaker 2', 'Sprecher 2', 'Talare 2', 'Taler 2'].map((owner, id) =>
      item({ id, owner }),
    )
    expect(ownersOf(voices)).toEqual([])
    expect(filterItems(voices, 'all', UNNAMED_VOICES)).toHaveLength(voices.length)
    // Andra is a first name too.
    expect(ownersOf([item({ id: 1, owner: 'Andra' })])).toEqual(['Andra'])
    // Some models write another hyphen, which looks the same.
    const hyphens = ['Anne-Marie', 'Anne\u2011Marie', 'Anne\u2010Marie'].map((owner, id) => item({ id, owner }))
    expect(ownersOf(hyphens)).toEqual(['Anne-Marie'])
  })
})

describe('people to pick', () => {
  const person = (name: string, meeting_ids: number[], is_me = false): KnownPerson => ({
    name,
    is_me,
    meeting_ids,
    last_meeting_title: `Meeting ${meeting_ids[0]}`,
    last_meeting_started_at: '2031-12-01T09:00:00Z',
  })

  it('gives the people of the meeting first, and says where the others come from', () => {
    const pick = peoplePicker(
      [person('Mia', [2, 1], true), person('Ola', [1]), person('Kari', [1]), person('Nora', [2])],
      [
        item({ id: 1, meeting_id: 1, owner: 'Per' }),
        item({ id: 2, meeting_id: 2, owner: 'KARI' }),
        item({ id: 3, meeting_id: 1, owner: 'Speaker 1' }),
        item({ id: 4, meeting_id: 1, owner: 'Speaker 1 (not sure)', edited: true }),
        item({ id: 5, meeting_id: 1, owner: 'others' }),
      ],
    )
    const here = (id: number) => pick(id).filter((p) => !p.from).map((p) => p.name)
    expect(here(1)).toEqual(['Mia', 'Kari', 'Ola', 'Per'])
    // Whoever has an item in a meeting can be picked there too.
    expect(here(2)).toEqual(['Mia', 'Kari', 'Nora'])
    expect(pick(1).filter((p) => p.from)).toEqual([{ name: 'Nora', from: expect.stringMatching(/^Meeting 2, .*2031/) as string }])
  })

  it('offers someone once when their name has another hyphen in an older meeting', () => {
    const pick = peoplePicker([person('Anne-Marie', [2]), person('Anne\u2011Marie', [1], true)], [])
    expect(pick(1)).toEqual([{ name: 'Anne-Marie' }])
    expect(pick(2)).toEqual([{ name: 'Anne-Marie' }])
  })
})

describe('meeting filter', () => {
  it('lists each meeting once, latest first, with its day', () => {
    const items = [
      item({ id: 1, meeting_id: 1 }),
      item({ id: 2, meeting_id: 2, meeting_started_at: '2026-12-08T09:00:00Z' }),
      item({ id: 3, meeting_id: 1 }),
    ]
    expect(meetingsOf(items, TODAY).map((m) => m.id)).toEqual([2, 1])
    expect(meetingsOf(items, TODAY)[0]?.label).toMatch(/^Weekly sync, .*8/)
    expect(filterItems(items, 'all', null, undefined, 1).map((i) => i.id)).toEqual([1, 3])
  })
})

describe('due date', () => {
  it('counts a day only when it was chosen or said as a date', () => {
    const friday = item({ id: 1, due_text: 'Friday', due_date: '2026-12-04', due_approximate: true })
    expect(setDate(friday)).toBeNull()
    expect(dueHint(friday)).toBe('Friday')
    const chosen = item({ id: 2, due_text: '2026-12-04', due_date: '2026-12-04' })
    expect(setDate(chosen)).toBe('2026-12-04')
    expect(dueHint(chosen)).toBeNull()
    expect(dueHint(item({ id: 3, due_text: 'after the release' }))).toBe('after the release')
    expect(dueHint(item({ id: 4 }))).toBeNull()
  })

  it('says the year of a day that is far away', () => {
    const today = new Date(2026, 11, 20)
    expect(formatDay('2026-12-04', today, 'en-GB')).toBe('Fri 4 Dec')
    expect(formatDay('2027-01-08', today, 'en-GB')).toBe('Fri 8 Jan')
    // Someone wrote the wrong year in January, and someone means the year after next.
    expect(formatDay('2026-01-08', today, 'en-GB')).toBe('8 Jan 2026')
    expect(formatDay('2028-03-01', today, 'en-GB')).toBe('1 Mar 2028')
  })
})

describe('summary without its action items', () => {
  it('leaves out the given lines, also with Windows line breaks', () => {
    const md = '## Summary\r\nText\r\n## Action items\r\n- One\r\n## Open questions\r\n- Why'
    expect(withoutLines(md, [{ start: 2, end: 4 }])).toBe('## Summary\nText\n## Open questions\n- Why')
    expect(withoutLines(md, [])).toBe(md)
    expect(withoutLines(md, undefined)).toBe(md)
    expect(linesIn(md, [{ start: 2, end: 4 }])).toBe('## Action items\n- One')
    expect(linesIn(md, [])).toBe('')
  })
})

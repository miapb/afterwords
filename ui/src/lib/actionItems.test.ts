import type { ActionItem, KnownPerson } from '../api/types'
import { dueGroup, dueHint, filterItems, formatDay, groupItems, linesIn, meetingsOf, NO_OWNER, openCount, ownersOf, peoplePicker, setDate, UNNAMED_VOICES, withoutLines } from './actionItems'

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
  owner_is_participant: false,
  in_summary: true,
  created_at: '2026-12-01T09:00:00Z',
  updated_at: '2026-12-01T09:00:00Z',
  meeting_title: 'Weekly sync',
  meeting_started_at: '2026-12-01T09:00:00Z',
  meeting_space: 'work',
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

  it('counts an unsure owner as no owner', () => {
    const items = [item({ id: 1, owner: 'Kari' }), item({ id: 2, owner: 'Kari (unclear)' }), item({ id: 3, owner: 'probably Ola' })]
    expect(ownersOf(items)).toEqual(['Kari'])
    expect(filterItems(items, 'all', 'Kari').map((i) => i.id)).toEqual([1])
    expect(filterItems(items, 'all', NO_OWNER).map((i) => i.id)).toEqual([2, 3])
  })
})

describe('owner as a name alone', () => {
  it('leaves out what a summary wrote that is not a name, and keeps what a person typed', () => {
    const items = [
      item({ id: 1, owner: 'Kari took the lead' }),
      item({ id: 2, owner: 'Kari, with Ola' }),
      item({ id: 3, owner: 'the chair' }),
      item({ id: 4, owner: 'Speaker 2' }),
      item({ id: 5, owner: 'Kari Nordmann' }),
      item({ id: 6, owner: 'the team', edited: true }),
    ]
    expect(ownersOf(items)).toEqual(['Kari Nordmann', 'the team'])
    expect(filterItems(items, 'all', NO_OWNER).map((i) => i.id)).toEqual([1, 2, 3])
  })

  it('counts a guess as no owner in every language of the summaries', () => {
    const guesses = ['Probably Ola', 'Kanskje Ola', 'Kanske Lena', 'Möjligen Lena', 'Måske Lene', 'Vielleicht Lena', 'Unklar']
    expect(ownersOf(guesses.map((owner, id) => item({ id, owner })))).toEqual([])
    const names = ['Åsa Öberg', 'Inga', 'Till Oderberg', 'Unn']
    expect(ownersOf(names.map((owner, id) => item({ id, owner })))).toHaveLength(names.length)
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
    expect(dueGroup(friday, new Date(2026, 11, 20))).toBe('none')
    const chosen = item({ id: 2, due_text: '2026-12-04', due_date: '2026-12-04' })
    expect(setDate(chosen)).toBe('2026-12-04')
    expect(dueHint(chosen)).toBeNull()
    expect(dueHint(item({ id: 3, due_text: 'after the release' }))).toBe('after the release')
    expect(dueHint(item({ id: 4 }))).toBeNull()
    expect(formatDay('2026-12-04', 'en-GB')).toBe('Fri 4 Dec')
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

import { QueryClient } from '@tanstack/react-query'
import { resetClient } from '../../api/client'
import { keys } from '../../api/queries'
import { NoteDrafts } from '../../lib/noteDrafts'
import { createMockServer } from '../../mocks/node'
import { createPendingDeletes } from './pendingDeletesContext'
import { quickCompares } from './quickCompares'
import { unsentQuestions } from './unsentQuestions'

const ofMeeting = (id: number) => [
  keys.meeting(id),
  keys.meetingDecisions(id),
  keys.transcript(id),
  keys.summaries(id),
  keys.summary(id, 1),
  keys.exportText(id, 'markdown', []),
  keys.pictures(id),
  keys.pictureData(id, 1),
  keys.compareInfo(id),
  keys.comparisons(id),
  keys.comparison(id, 1),
  keys.questions(id),
  keys.earlierMeetings(id),
  keys.meetingUsage(id),
  keys.actionItems({ meeting_id: id }),
]

describe('deleting a meeting', () => {
  afterEach(() => {
    unsentQuestions.clear()
    quickCompares.clear()
  })

  // The service gives the id of the last meeting, once deleted, to the next one.
  it.each(['here', 'elsewhere already'])('keeps nothing of one deleted %s for the next meeting with its id, and leaves the others alone', async (where) => {
    const { server, db } = createMockServer('default')
    if (where !== 'here') db.meetings = db.meetings.filter((meeting) => meeting.id !== 1)
    server.listen()
    resetClient()
    const client = new QueryClient()
    for (const id of [1, 2]) {
      for (const key of ofMeeting(id)) client.setQueryData(key, `of ${id}`)
      unsentQuestions.set(id, 'Who books the room?')
      quickCompares.add(id)
    }
    const drafts = new NoteDrafts({ save: () => Promise.reject(new Error('not now')), delayMs: 60_000 })
    for (const id of [1, 2]) drafts.edit(id, 'Bring the plan')
    const deletes = createPendingDeletes(client, [drafts])
    deletes.schedule(1, 'Trial')

    expect(await deletes.flushAll()).toBe(true)

    expect(ofMeeting(1).filter((key) => client.getQueryData(key) !== undefined)).toEqual([])
    expect(ofMeeting(2).filter((key) => client.getQueryData(key) === undefined)).toEqual([])
    expect([...unsentQuestions.keys()]).toEqual([2])
    expect([...quickCompares]).toEqual([2])
    expect([1, 2].map((id) => drafts.get(id)?.text)).toEqual([undefined, 'Bring the plan'])
    drafts.discard(2)
    server.close()
  })
})

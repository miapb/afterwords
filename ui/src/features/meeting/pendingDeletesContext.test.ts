import { QueryClient } from '@tanstack/react-query'
import { resetClient } from '../../api/client'
import { keys } from '../../api/queries'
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
]

describe('deleting a meeting', () => {
  afterEach(() => {
    unsentQuestions.clear()
    quickCompares.clear()
  })

  // The service gives the id of the last meeting, once deleted, to the next one.
  it('keeps nothing of it for the next meeting with its id, and leaves the others alone', async () => {
    const { server } = createMockServer('default')
    server.listen()
    resetClient()
    const client = new QueryClient()
    for (const id of [1, 2]) {
      for (const key of ofMeeting(id)) client.setQueryData(key, `of ${id}`)
      unsentQuestions.set(id, 'Who books the room?')
      quickCompares.add(id)
    }
    const deletes = createPendingDeletes(client)
    deletes.schedule(1, 'Trial')

    expect(await deletes.flushAll()).toBe(true)

    expect(ofMeeting(1).filter((key) => client.getQueryData(key) !== undefined)).toEqual([])
    expect(ofMeeting(2).filter((key) => client.getQueryData(key) === undefined)).toEqual([])
    expect([...unsentQuestions.keys()]).toEqual([2])
    expect([...quickCompares]).toEqual([2])
    server.close()
  })
})

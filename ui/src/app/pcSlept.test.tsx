import { render, screen, within } from '@testing-library/react'
import { resetClient } from '../api/client'
import type { Sleep } from '../api/types'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
  vi.restoreAllMocks()
})

function renderMeeting(sleeps: Sleep[], prepare?: (db: ReturnType<typeof createMockServer>['db']) => unknown) {
  const { server, db } = createMockServer('default')
  const meeting = db.meetings.find((m) => m.id === 1)
  if (!meeting) throw new Error('no meeting')
  meeting.sleeps = sleeps
  prepare?.(db)
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  window.location.hash = '#/meetings/1'
  const client = createQueryClient()
  const view = render(
    <Providers client={client}>
      <App />
    </Providers>,
  )
  stop = () => {
    view.unmount()
    client.clear()
    server.close()
  }
}

const slept = (min: number, at_ms: number): Sleep => ({
  started_at: new Date(2026, 2, 2, 9, min).toISOString(),
  ended_at: new Date(2026, 2, 2, 9, min + 5).toISOString(),
  at_ms,
})

describe('a recording during which the PC slept', () => {
  it('says so under the title and at that place in the transcript', async () => {
    renderMeeting([slept(12, 15_000), slept(30, 9_999_999)])
    expect(await screen.findByText(/^The PC slept from .* and from .*, so those parts were not recorded\.$/)).toBeVisible()
    const drawer = await screen.findByRole('complementary', { name: 'Transcript' })
    const rows = (await within(drawer).findAllByRole('listitem')).map((row) => row.textContent)
    const gaps = rows.flatMap((text, i) => (/^The PC slept .* Not recorded\.$/.test(text) ? [i] : []))
    expect(gaps).toEqual([2, rows.length - 1])
    expect(rows[1]).toContain('0:10')
    expect(rows[3]).toContain('0:15')
  })

  it('waits with the place in the transcript until the rest is written', async () => {
    renderMeeting([slept(12, 9_999_999)], (db) => {
      const meeting = db.meetings.find((m) => m.id === 1)
      const job = db.jobs.filter((j) => j.meeting_id === 1).at(-1)
      if (!meeting || !job) throw new Error('no job')
      meeting.status = 'processing'
      Object.assign(job, { kind: 'process', step: 'transcribe', state: 'running', progress: 0.3 })
    })
    const drawer = await screen.findByRole('complementary', { name: 'Transcript' })
    await within(drawer).findByText('The rest of the recording is still to be transcribed.')
    expect(within(drawer).queryByText(/The PC slept/)).toBeNull()
    expect(screen.getByText(/^The PC slept from/)).toBeVisible()
  })

  it('says nothing about any other', async () => {
    renderMeeting([])
    await within(await screen.findByRole('complementary', { name: 'Transcript' })).findAllByRole('listitem')
    expect(screen.queryByText(/The PC slept/)).toBeNull()
  })
})

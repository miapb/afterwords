import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'
import styles from '../features/meeting/TranscriptDrawer.module.css'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

const WAIT = { timeout: 5000 }

async function record(prepare?: (db: ReturnType<typeof createMockServer>['db']) => void) {
  const { server, db } = createMockServer('default')
  prepare?.(db)
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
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
  const user = userEvent.setup()
  const [button] = await screen.findAllByRole('button', { name: 'New recording' }, WAIT)
  if (!button) throw new Error('no button')
  await user.click(button)
  await waitFor(() => expect(db.recording).not.toBeNull(), WAIT)
  const drawer = await screen.findByRole('complementary', { name: 'Transcript' }, WAIT)
  return { db, user, drawer }
}

describe('the transcript while recording', () => {
  it('says that lines are coming, shows them as they come, and that the rest follows after Stop', async () => {
    const { db, drawer } = await record()
    expect(await within(drawer).findByText(/^The transcript appears here while you record/, undefined, WAIT)).toBeInTheDocument()
    if (!db.recording) throw new Error('not recording')
    db.recording.startedAt -= 10_000
    expect(await within(drawer).findByText(/servers are almost full/, undefined, WAIT)).toBeInTheDocument()
    expect(within(drawer).getByText(/^Live\. .* The last part is added after you stop\.$/)).toBeInTheDocument()
    expect(within(drawer).queryByText(/servers/)?.closest('li')).toHaveTextContent('others')
  })

  it('shows the newest words before their line is finished, and then only the line', async () => {
    const { db, drawer } = await record()
    if (!db.recording) throw new Error('not recording')
    // The clock stands still 7.5 seconds in: the second line is half said.
    db.recording.pausedAt = Date.now()
    db.recording.startedAt = db.recording.pausedAt - 7500
    const newest = await within(drawer).findByText('Two of our servers are almost full, so', undefined, WAIT)
    expect(newest).toHaveClass(styles.newest ?? '')
    expect(newest.closest('li')).toHaveTextContent('others')
    expect(within(drawer).getByText(/We take the capacity first/)).not.toHaveClass(styles.newest ?? '')
    // The words are never gone in between, while the finished line is fetched.
    const seen: boolean[] = []
    const watcher = new MutationObserver(() => seen.push(drawer.textContent.includes('Two of our servers')))
    watcher.observe(drawer, { childList: true, subtree: true, characterData: true })
    db.recording.startedAt -= 2000
    const line = await within(drawer).findByText(/move something this week/, undefined, WAIT)
    expect(line).not.toHaveClass(styles.newest ?? '')
    expect(within(drawer).getAllByText(/servers/)).toHaveLength(1)
    watcher.disconnect()
    expect(seen).not.toContain(false)
  })

  it('says that the text comes later on a PC that is too slow for the newest words', async () => {
    const { db, drawer } = await record()
    if (!db.recording) throw new Error('not recording')
    db.recording.liveSlow = true
    db.recording.startedAt -= 7500
    expect(await within(drawer).findByText(/^Live, about half a minute behind/, undefined, WAIT)).toBeInTheDocument()
    expect(within(drawer).queryByText(/servers/)).not.toBeInTheDocument()
  })

  it('says when the PC did not keep up, and keeps what was written', async () => {
    const { db, drawer } = await record()
    if (!db.recording) throw new Error('not recording')
    db.recording.startedAt -= 6000
    await within(drawer).findByText(/We take the capacity first/, undefined, WAIT)
    db.recording.liveEnded = true
    expect(await within(drawer).findByText(/^This PC could not keep up/, undefined, WAIT)).toBeInTheDocument()
    expect(within(drawer).getByText(/We take the capacity first/)).toBeInTheDocument()
  })

  it('waits until the recording ends when it is turned off', async () => {
    const { drawer } = await record((db) => {
      db.settings.live_transcript = false
    })
    expect(await within(drawer).findByText('The transcript is written after you stop recording.', undefined, WAIT)).toBeInTheDocument()
  })
})

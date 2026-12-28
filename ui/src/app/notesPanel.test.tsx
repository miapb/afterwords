import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import type { Scenario } from '../mocks/data'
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
})

function renderApp(hash: string, scenario: Scenario = 'default') {
  const { server, db } = createMockServer(scenario)
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  window.location.hash = hash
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
  return { db, user: userEvent.setup() }
}


const editor = () => screen.findByRole<HTMLTextAreaElement>('textbox', { name: 'Your notes' })
const toggle = () => screen.findByRole('button', { name: 'Notes' })

describe('your notes beside the page', () => {
  it('start open where there is no summary to read, without taking the focus', async () => {
    const { db } = renderApp('#/')
    const meeting = db.meetings.find((m) => !m.recorded)
    expect(meeting).toBeDefined()
    window.location.hash = `#/meetings/${String(meeting?.id)}`
    expect(await editor()).not.toHaveFocus()
    expect(localStorage.getItem('meetingnotes.notesBeside')).toBeNull()
  })

  it('stay on the screen after Stop, with the text and the focus', async () => {
    const { db, user } = renderApp('#/meetings/9', 'recording')
    const live = await editor()
    await user.clear(live)
    await user.type(live, 'Ask about the oven')
    const meeting = db.meetings.find((m) => m.status === 'recording')
    if (!meeting) throw new Error('nothing records')
    meeting.status = 'queued'
    db.revision += 1
    expect(await toggle()).toHaveAttribute('aria-pressed', 'true')
    const beside = await editor()
    expect(beside).not.toBe(live)
    expect(beside).toHaveValue('Ask about the oven')
    await waitFor(() => expect(beside).toHaveFocus())
  })

  it('make room for the transcript, and keep what was typed', async () => {
    const { user } = renderApp('#/meetings/1')
    await user.click(await toggle())
    await user.type(await editor(), ' and more')
    await user.click(screen.getByRole('button', { name: 'Transcript' }))
    expect(screen.queryByRole('textbox', { name: 'Your notes' })).toBeNull()
    expect(screen.getByRole('complementary', { name: 'Transcript' })).toBeVisible()
    await user.click(await toggle())
    expect((await editor()).value).toMatch(/ and more$/)
  })

  it('open the form for the notes of someone else', async () => {
    const { user } = renderApp('#/meetings/4')
    await user.click(await toggle())
    await user.click(screen.getByRole('button', { name: 'Add someone’s notes' }))
    expect(await screen.findByRole('tab', { name: /^(Combined|Others)/ })).toHaveAttribute('aria-selected', 'true')
  })
})

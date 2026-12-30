import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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
  vi.restoreAllMocks()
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

  it('stay after Stop, also when the transcript was opened or closed before it', async () => {
    const { db, user } = renderApp('#/meetings/9', 'recording')
    await user.click(await screen.findByRole('button', { name: 'Transcript' }))
    await user.type(await editor(), 'Ask about the oven')
    const meeting = db.meetings.find((m) => m.status === 'recording')
    if (!meeting) throw new Error('nothing records')
    meeting.status = 'queued'
    db.revision += 1
    expect(await toggle()).toHaveAttribute('aria-pressed', 'true')
    await waitFor(async () => expect(await editor()).toHaveFocus())
  })

  it('leave a half-filled form for the notes of someone else as it is', async () => {
    const { user } = renderApp('#/meetings/4')
    await user.click(await toggle())
    const add = screen.getByRole('button', { name: 'Add someone’s notes' })
    await user.click(add)
    const form = within(await screen.findByRole('form', { name: 'Add notes' }))
    const [name] = form.getAllByRole('textbox')
    if (!name) throw new Error('no field')
    await user.type(name, 'Kari')
    await user.click(add)
    expect(form.getAllByRole('textbox')[0]).toBe(name)
    expect(name).toHaveValue('Kari')
    expect(name).toHaveFocus()
  })

  it('start open in a narrow window only for a meeting that has nothing else, and close with Escape there', async () => {
    vi.spyOn(window, 'matchMedia').mockImplementation(
      (query) =>
        ({ matches: query.includes('max-width'), media: query, addEventListener: () => undefined, removeEventListener: () => undefined }) as unknown as MediaQueryList,
    )
    const { db, user } = renderApp('#/meetings/1')
    expect(await toggle()).toHaveAttribute('aria-pressed', 'false')
    db.comparisons = []
    for (const m of db.meetings) m.otherNotes = []
    window.location.hash = `#/meetings/${String(db.meetings.find((m) => !m.recorded)?.id)}`
    await user.click(await editor())
    // Escape on a picture shown large is for the picture.
    const picture = document.createElement('dialog')
    ;(await editor()).closest('aside')?.append(picture)
    fireEvent.keyDown(picture, { key: 'Escape' })
    picture.remove()
    expect(await toggle()).toHaveAttribute('aria-pressed', 'true')
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Your notes' })).toBeNull())
    expect(await toggle()).toHaveFocus()
  })

  it('leave the form of Compare notes free in a narrow window', async () => {
    vi.spyOn(window, 'matchMedia').mockImplementation(
      (query) =>
        ({ matches: query.includes('max-width: 1'), media: query, addEventListener: () => undefined, removeEventListener: () => undefined }) as unknown as MediaQueryList,
    )
    const { user } = renderApp('#/')
    await user.click(await screen.findByRole('button', { name: 'More ways to start' }))
    await user.click(screen.getByRole('menuitem', { name: 'Compare notes' }))
    expect(await screen.findByRole('form', { name: 'Notes from person 1' })).toBeInTheDocument()
    expect(await toggle()).toHaveAttribute('aria-pressed', 'false')
  })

  it('stay closed in a narrow window for a meeting with notes from others to read', async () => {
    vi.spyOn(window, 'matchMedia').mockImplementation(
      (query) =>
        ({ matches: query.includes('max-width'), media: query, addEventListener: () => undefined, removeEventListener: () => undefined }) as unknown as MediaQueryList,
    )
    renderApp('#/meetings/11')
    expect(await screen.findByRole('tab', { name: /^Combined summary/ })).toBeInTheDocument()
    expect(await toggle()).toHaveAttribute('aria-pressed', 'false')
  })
})

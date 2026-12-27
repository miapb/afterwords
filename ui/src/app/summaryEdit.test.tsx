import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { resetClient } from '../api/client'
import { MOCK_CONNECTION } from '../api/connection'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  vi.useRealTimers()
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

function renderApp(hash: string) {
  const { server, db } = createMockServer('default')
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
  return { db, server, user: userEvent.setup({ advanceTimers: (ms) => (vi.isFakeTimers() ? vi.advanceTimersByTime(ms) : undefined) }) }
}

describe('editing the summary', () => {
  it('keeps the text when it cannot be saved, and gives it up on Escape', async () => {
    const { db, user } = renderApp('#/meetings/1')
    const summary = await screen.findByRole('region', { name: 'Summary' })
    await user.click(await within(summary).findByRole('button', { name: 'Edit the summary' }))
    // A newer version came meanwhile, as after Redo summary.
    const latest = db.summaries.filter((s) => s.meeting_id === 1).at(-1)
    if (!latest) throw new Error('no summary')
    db.summaries.push({ ...latest, id: Math.max(...db.summaries.map((s) => s.id)) + 1 })
    const editor = within(summary).getByRole('textbox', { name: 'Summary text' })
    await user.type(editor, ' More.')
    await user.tab()

    expect(await within(summary).findByRole('alert')).toHaveTextContent(/newer version/)
    expect(editor).toHaveValue(`${latest.body_markdown} More.`)
    await user.click(editor)
    await user.keyboard('{Escape}')
    await waitFor(() => expect(within(summary).queryByRole('textbox')).not.toBeInTheDocument())
  })

  describe('when the app or the meeting is left', () => {
    async function typeMore() {
      const app = renderApp('#/meetings/1')
      const summary = await screen.findByRole('region', { name: 'Summary' })
      await app.user.click(await within(summary).findByRole('button', { name: 'Edit the summary' }))
      const versions = () => app.db.summaries.filter((s) => s.meeting_id === 1)
      const latest = versions().at(-1)
      if (!latest) throw new Error('no summary')
      const editor = () => within(screen.getByRole('region', { name: 'Summary' })).getByRole('textbox', { name: 'Summary text' })
      const newVersion = () => app.db.summaries.push({ ...latest, id: Math.max(...app.db.summaries.map((s) => s.id)) + 1 })
      return { ...app, versions, editor, newVersion, more: `${latest.body_markdown} More.` }
    }

    it('saves what was typed a moment before the app closes', async () => {
      const { user, versions, editor, more } = await typeMore()
      await user.type(editor(), ' More.')
      expect(await window.meetingNotes?.flushNotes()).toBe(true)
      expect(versions().at(-1)?.body_markdown).toBe(more)
    })

    it('says so when the text cannot be saved, so that Quit asks first', async () => {
      const { user, editor, newVersion, more } = await typeMore()
      newVersion()
      await user.type(editor(), ' More.')
      expect(await window.meetingNotes?.flushNotes()).toBe(false)
      expect(editor()).toHaveValue(more)
      // Given up on Escape, there is nothing left to ask about.
      await user.keyboard('{Escape}{Escape}')
      await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Summary text' })).not.toBeInTheDocument())
      expect(await window.meetingNotes?.flushNotes()).toBe(true)
    })

    it('keeps a text that could not be saved for when the meeting is opened again', async () => {
      const { user, editor, newVersion, more } = await typeMore()
      newVersion()
      await user.type(editor(), ' More.')
      window.location.hash = '#/meetings/2'
      await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Summary text' })).not.toBeInTheDocument())
      window.location.hash = '#/meetings/1'
      await waitFor(() => expect(editor()).toHaveValue(more))
      expect(await screen.findByText(/newer version/)).toBeInTheDocument()
      expect(editor()).not.toHaveFocus()
      await user.click(editor())
      await user.keyboard('{Escape}')
      await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Summary text' })).not.toBeInTheDocument())
    })

    it('tries once more on Escape before it gives the text up', async () => {
      const { user, server, versions, editor, more } = await typeMore()
      server.use(http.put(`${MOCK_CONNECTION.baseUrl}/meetings/1/summary`, () => HttpResponse.error(), { once: true }))
      await user.type(editor(), ' More.')
      expect(await screen.findByText(/Your text is kept here/)).toBeInTheDocument()
      await user.keyboard('{Escape}')
      await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Summary text' })).not.toBeInTheDocument())
      expect(versions().at(-1)?.body_markdown).toBe(more)
      await waitFor(() => expect(screen.getByRole('button', { name: 'Edit the summary' })).toHaveFocus())
    })

    it('tries again by itself, and does not close the field under the hands of the person', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ['setTimeout', 'clearTimeout'] })
      const { user, server, versions, editor, more } = await typeMore()
      server.use(http.put(`${MOCK_CONNECTION.baseUrl}/meetings/1/summary`, () => HttpResponse.error()))
      await user.type(editor(), ' More.')
      await user.tab()
      expect(await screen.findByText(/Your text is kept here/)).toBeInTheDocument()
      await user.click(editor())
      server.resetHandlers()
      await vi.advanceTimersByTimeAsync(5000)
      await waitFor(() => expect(versions().at(-1)?.body_markdown).toBe(more))
      await waitFor(() => expect(screen.queryByText(/Your text is kept here/)).not.toBeInTheDocument())
      expect(editor()).toHaveFocus()
      await user.tab()
      await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Summary text' })).not.toBeInTheDocument())
      expect(screen.getByRole('region', { name: 'Summary' })).toHaveTextContent('More.')
    })
  })

  it('opens the text on a click and saves by itself, as one new version', async () => {
    const { db, user } = renderApp('#/meetings/1')
    const summary = await screen.findByRole('region', { name: 'Summary' })
    const before = db.summaries.filter((s) => s.meeting_id === 1).length
    await user.click(await within(summary).findByText(/went through what is left/))
    const editor = within(summary).getByRole('textbox', { name: 'Summary text' })
    expect(within(summary).queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
    await user.clear(editor)
    await user.type(editor, 'A shorter summary written by hand.')

    // Saved while the field is still open.
    await waitFor(() => expect(db.summaries.at(-1)?.body_markdown).toBe('A shorter summary written by hand.'))
    await user.type(editor, ' And more.')
    await user.tab()

    expect(await within(summary).findByText('A shorter summary written by hand. And more.')).toBeInTheDocument()
    await waitFor(() => expect(within(summary).queryByRole('textbox')).not.toBeInTheDocument())
    const versions = db.summaries.filter((s) => s.meeting_id === 1)
    expect(versions).toHaveLength(before + 1)
    expect(versions.at(-1)?.engine).toBe('edited')
  })

  it('shows the edited text also when the latest version was chosen from the menu before', async () => {
    const { db, user } = renderApp('#/meetings/1')
    // A second one, as after Redo summary.
    const first = db.summaries.find((s) => s.meeting_id === 1)
    if (!first) throw new Error('no summary')
    db.summaries.push({ ...first, id: Math.max(...db.summaries.map((s) => s.id)) + 1 })
    const summary = await screen.findByRole('region', { name: 'Summary' })
    await user.click(await within(summary).findByRole('button', { name: 'Summary version' }))
    await user.click(await screen.findByRole('menuitemradio', { name: /latest/ }))
    await user.click(within(summary).getByRole('button', { name: 'Edit the summary' }))
    const editor = within(summary).getByRole('textbox', { name: 'Summary text' })
    await user.clear(editor)
    await user.type(editor, 'My own words.{Escape}')
    // Only the latest version can be edited, and only when the field is closed.
    expect(await within(summary).findByRole('button', { name: 'Edit the summary' })).toBeInTheDocument()
    expect(within(summary).getByText('My own words.')).toBeInTheDocument()
  })

  it('opens from the pencil too, and stores nothing when nothing was changed', async () => {
    const { db, user } = renderApp('#/meetings/1')
    const summary = await screen.findByRole('region', { name: 'Summary' })
    const before = db.summaries.length
    await user.click(await within(summary).findByRole('button', { name: 'Edit the summary' }))
    expect(within(summary).getByRole('textbox', { name: 'Summary text' })).toHaveFocus()
    await user.keyboard('{Escape}')

    await waitFor(() => expect(within(summary).queryByRole('textbox')).not.toBeInTheDocument())
    expect(db.summaries).toHaveLength(before)
    expect(within(summary).getByRole('button', { name: 'Edit the summary' })).toHaveFocus()
  })
})

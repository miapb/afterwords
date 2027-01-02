import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { openTab } from './openTab'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

function renderApp(hash: string) {
  const { server, db } = createMockServer('said')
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

const lineOf = (db: ReturnType<typeof renderApp>['db'], task: string) => {
  const line = db.actionItems.find((i) => i.task === task)?.said?.lines[0]
  if (!line) throw new Error(`no line for ${task}`)
  return line
}
const rowOf = async (task: string) => {
  const row = (await screen.findByRole('checkbox', { name: task })).closest('li')
  if (!row) throw new Error(`no row for ${task}`)
  return within(row)
}

const FRONT_PAGE = 'Write the text for the front page'

test('a time after a task opens the transcript at its line', async () => {
  const { db, user } = renderApp('#/meetings/24')
  await openTab(user, /^Action items/)
  const row = await rowOf(FRONT_PAGE)
  await user.click(row.getByRole('button', { name: new RegExp(`^Open the transcript at [\\d:]+: ${FRONT_PAGE}$`) }))
  expect(await screen.findByText(lineOf(db, FRONT_PAGE).text)).toBeVisible()
})

test('a time in the list of all action items opens the meeting at the line', async () => {
  const { db, user } = renderApp('#/action-items')
  const row = await rowOf(FRONT_PAGE)
  await user.click(row.getByRole('button', { name: /^Open the transcript at/ }))
  const line = lineOf(db, FRONT_PAGE)
  await waitFor(() => expect(window.location.hash).toMatch(new RegExp(`^#/meetings/24\\b.*line=${String(line.segment_id)}`)))
  expect(await screen.findByText(line.text)).toBeVisible()
})

test('what the transcript does not show is said under the task, until it is done', async () => {
  const { user } = renderApp('#/meetings/24')
  await openTab(user, /^Action items/)
  const row = await rowOf('Ask the printer about the new brochure')
  expect(row.getByText(/Jonas neither speaks nor is named there/)).toBeVisible()
  const box = row.getByRole('checkbox')
  expect(box).toHaveAccessibleDescription(/Check the person: Jonas neither speaks/)
  await user.click(box)
  await waitFor(() => expect(screen.queryByText(/neither speaks/)).not.toBeInTheDocument())
  const missing = await rowOf('Send the newsletter')
  expect(missing.getByText(/it was not found in the transcript/)).toBeVisible()
  expect(missing.queryByRole('button', { name: /^Open the transcript/ })).not.toBeInTheDocument()
})

test('a decision shows when it was said, and one that was not found says so', async () => {
  const { user } = renderApp('#/meetings/24')
  await openTab(user, /^Decisions/)
  expect(await screen.findByText(/^Check the decision/)).toBeVisible()
  const decision = 'The website goes live on 14 March.'
  await user.click(screen.getByRole('button', { name: new RegExp(`^Open the transcript at [\\d:]+: ${decision}$`) }))
  expect(await screen.findByText('Then 14 March is realistic for going live.')).toBeVisible()
})

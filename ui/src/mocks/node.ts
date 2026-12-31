import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { MOCK_CONNECTION } from '../api/connection'
import { createDb, type MockDb, type Scenario } from './data'
import { createHandlers } from './handlers'
import { requests } from './requests'

export function createMockServer(scenario: Scenario = 'default'): { server: ReturnType<typeof setupServer>; db: MockDb } {
  // MSW stops answering for all of them when one is closed.
  if (requests.listens()) throw new Error('Close the mock service of the test before this one first')
  const db = createDb(scenario)
  const handlers = createHandlers(db, MOCK_CONNECTION.baseUrl, MOCK_CONNECTION.token)
  // The handler that checks the token looks at every request, so MSW counts them all as handled and sends on what no
  // other handler knows, whatever onUnhandledFrame says.
  const rest = http.all('*', ({ request }) => {
    requests.unanswered.push(`${request.method} ${request.url}`)
    return HttpResponse.error()
  })
  const server = setupServer(...handlers, rest)
  requests.listens = () => Boolean(server.readyState)
  return { server, db }
}

import { setupWorker } from 'msw/browser'
import { MOCK_CONNECTION } from '../api/connection'
import { createDb, type Scenario } from './data'
import { createHandlers } from './handlers'

const SCENARIOS: readonly Scenario[] = [
  'default',
  'recording',
  'online',
  'call',
  'call-over',
  'nosignal',
  'lowdisk',
  'empty',
  'nomic',
  'firstrun',
  'localgeneral',
  'oldmodel',
  'nobackup',
  'backuprunning',
  'backupfailed',
  'backupold',
  'restored',
  'damaged',
  'nocopies',
  'newpc',
  'retention',
  'standup',
  'series',
  'manyseries',
  'call-calendar',
  'room-meeting',
  'outlook',
  'calendar',
]

/** Starts the in-browser mock service. `?scenario=recording` or `?scenario=empty` picks another data set. */
export async function startMockService() {
  const requested = new URLSearchParams(window.location.search).get('scenario')
  const scenario = SCENARIOS.find((s) => s === requested) ?? 'default'
  const db = createDb(scenario)
  const worker = setupWorker(...createHandlers(db, MOCK_CONNECTION.baseUrl, MOCK_CONNECTION.token))
  await worker.start({ onUnhandledFrame: 'bypass', quiet: true })
}

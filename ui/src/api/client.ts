import { isTauri } from '@tauri-apps/api/core'
import createClient, { type Client } from 'openapi-fetch'
import { isPhone } from '../lib/system'
import { phoneFetch } from '../phone/request'
import { getConnection } from './connection'
import { ApiError, fieldProblems, problemText } from './errors'
import type { paths } from './schema'

export type ApiClient = Client<paths>

let client: Promise<ApiClient> | null = null

export function getClient(): Promise<ApiClient> {
  client ??= getConnection().then(
    ({ baseUrl, token }) =>
      createClient<paths>({
        baseUrl,
        headers: { Authorization: `Bearer ${token}` },
        fetch: timedFetch(REQUEST_TIMEOUT_MS),
      }),
    (error: unknown) => {
      client = null
      throw error
    },
  )
  return client
}

export const REQUEST_TIMEOUT_MS = 20_000
/** Longer than the service takes to give up on a calendar (CONNECT_S), so that its own reason is shown. */
export const CALENDAR_TIMEOUT_MS = 100_000
/** An import answers when the audio is copied in: seconds for an hour, a minute for M4A, more on a slow PC. The longest file has 8 hours. */
export const IMPORT_TIMEOUT_MS = 30 * 60_000

export class TimeoutError extends Error {
  constructor() {
    super('The service did not answer in time.')
    this.name = 'TimeoutError'
  }
}

/** A fetch that gives up after `ms`, so a hung request cannot hold up the ones after it. */
export function timedFetch(ms: number) {
  return (request: Request): Promise<Response> => {
    const controller = new AbortController()
    const abort = () => controller.abort()
    request.signal.addEventListener('abort', abort)
    let timer: ReturnType<typeof setTimeout> | undefined
    const timeout = new Promise<never>((_, reject) => {
      timer = setTimeout(() => {
        // First: a browser's fetch fails as soon as it is aborted, and then that would be the reason given.
        reject(new TimeoutError())
        controller.abort()
      }, ms)
    })
    // Looked up per request, so a fetch replaced later (test mocks, a shell plugin) is used.
    const answer = isPhone() && isTauri() ? phoneFetch(request) : globalThis.fetch(request, { signal: controller.signal })
    return Promise.race([answer, timeout]).finally(() => {
      clearTimeout(timer)
      request.signal.removeEventListener('abort', abort)
    })
  }
}

/** For tests: forget the client so the next call connects again. */
export function resetClient() {
  client = null
}

interface FetchResult<T> {
  data?: T
  error?: unknown
  response: Response
}

/** The response data, or an ApiError with readable text. */
export async function unwrap<T>(request: Promise<FetchResult<T>>): Promise<T> {
  const { data, error, response } = await request
  if (!response.ok) throw new ApiError(response.status, problemText(response.status, error), fieldProblems(error))
  return data as T
}

export async function api<T>(run: (client: ApiClient) => Promise<FetchResult<T>>): Promise<T> {
  return unwrap(run(await getClient()))
}

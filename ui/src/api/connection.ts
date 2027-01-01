import { invoke, isTauri } from '@tauri-apps/api/core'
import { isPhone } from '../lib/system'
import { PHONE_BASE_URL } from '../phone/request'

export interface Connection {
  baseUrl: string
  token: string
}

/** Not the port of a development service (README.md): what the mock service does not answer must not reach one. */
export const MOCK_CONNECTION: Connection = { baseUrl: 'http://127.0.0.1:8766', token: 'mock-token-not-secret' }

/**
 * Where the service runs and its token. The one place that knows.
 *
 * Desktop app: the shell starts `meetingnotes serve` with a token it made and hands over
 * `{baseUrl, token}` through its `connection` command. Keep the token in memory only: never
 * localStorage, never a log line.
 */
export function getConnection(): Promise<Connection> {
  // The service only answers the app it is a part of, so there is no token.
  if (isPhone() && isTauri()) return Promise.resolve({ baseUrl: PHONE_BASE_URL, token: '' })
  if (isTauri()) {
    return invoke<Connection>('connection').catch((error: unknown) => {
      throw new ConnectionError(String(error))
    })
  }
  if (import.meta.env.MODE === 'mock') return Promise.resolve(MOCK_CONNECTION)
  // DEV is false in a build, so the dev token is dropped from the bundle with this branch.
  if (import.meta.env.DEV) {
    const baseUrl = import.meta.env.VITE_MEETINGNOTES_URL
    const token = import.meta.env.VITE_MEETINGNOTES_TOKEN
    if (baseUrl && token) return Promise.resolve({ baseUrl: baseUrl.replace(/\/+$/, ''), token })
    return Promise.reject(
      new ConnectionError(
        'VITE_MEETINGNOTES_URL and VITE_MEETINGNOTES_TOKEN are not set. Copy .env.example to .env.local and fill them in.',
      ),
    )
  }
  return Promise.reject(new ConnectionError('No connection to the service is configured in this build.'))
}

export class ConnectionError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'ConnectionError'
  }
}

import { isTauri } from '@tauri-apps/api/core'
import { useEffect, useState } from 'react'
import { isLevels, parseEvents } from '../lib/levels'
import { isPhone } from '../lib/system'
import { recorderStatus } from '../phone/recorder'
import { getConnection } from './connection'
import type { RecordingLevels } from './types'

const RECONNECT_MS = 1000
const PHONE_POLL_MS = 100

/**
 * The recorder's level meters from the service's event stream, while `active`. At most one reading
 * per `minIntervalMs` reaches the page. Meters are decoration: a failed stream is retried quietly.
 */
export function useRecordingLevels(active: boolean, minIntervalMs: number): RecordingLevels | null {
  const [levels, setLevels] = useState<RecordingLevels | null>(null)
  useEffect(() => {
    if (!active) return
    const controller = new AbortController()
    let shownAt = -Infinity
    const follow = isPhone() && isTauri() ? pollPhone : streamLevels
    void follow(controller.signal, (reading) => {
      const now = performance.now()
      // Some slack, so readings that arrive a little early are not dropped every other time.
      if (now - shownAt < minIntervalMs * 0.8) return
      shownAt = now
      setLevels(reading)
    })
    return () => {
      controller.abort()
      setLevels(null)
    }
  }, [active, minIntervalMs])
  return active ? levels : null
}

async function streamLevels(signal: AbortSignal, onReading: (levels: RecordingLevels) => void) {
  while (!signal.aborted) {
    try {
      const { baseUrl, token } = await getConnection()
      const response = await globalThis.fetch(`${baseUrl}/recording/levels`, {
        headers: { Authorization: `Bearer ${token}`, Accept: 'text/event-stream' },
        signal,
      })
      if (response.ok && response.body) await readEvents(response.body, onReading)
    } catch {
      // Aborted, or the service is away: the state poll says so, not the meters.
    }
    await wait(RECONNECT_MS, signal)
  }
}

/** The phone's recorder is asked, as it is a part of the app. It has one source, the microphone. */
async function pollPhone(signal: AbortSignal, onReading: (levels: RecordingLevels) => void) {
  while (!signal.aborted) {
    const status = await recorderStatus().catch(() => null)
    if (status) {
      const mic = { level: status.level, signal: !status.mic_silent }
      onReading({ mic, system: { level: 0, signal: true } })
    }
    await wait(PHONE_POLL_MS, signal)
  }
}

async function readEvents(body: ReadableStream<Uint8Array>, onReading: (levels: RecordingLevels) => void) {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) return
    const { events, rest } = parseEvents(buffer + decoder.decode(value, { stream: true }))
    buffer = rest
    const latest = events.filter(isLevels).at(-1)
    if (latest) onReading(latest)
  }
}

function wait(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) {
      resolve()
      return
    }
    const timer = setTimeout(done, ms)
    signal.addEventListener('abort', done, { once: true })
    function done() {
      clearTimeout(timer)
      signal.removeEventListener('abort', done)
      resolve()
    }
  })
}

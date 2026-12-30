import type { SummaryModelStatus } from '../api/types'

const GB = 1_000_000_000

/** "10 GB" */
export function gigabytes(bytes: number): string {
  return `${Math.round(bytes / GB)} GB`
}

/** "4.1 of 10 GB"; never the whole size before it is all here. */
export function downloadedGigabytes(model: SummaryModelStatus): string {
  const done = Math.min(model.done_bytes, model.size_bytes)
  return `${(Math.floor(done / (GB / 10)) / 10).toFixed(1)} of ${gigabytes(model.size_bytes)}`
}

/** What a running download does now, in a sentence; `bytes` false leaves out what changes each second. */
export function downloadText(model: SummaryModelStatus, bytes = true): string {
  switch (model.phase) {
    case 'waiting_for_speech_model':
      return 'The speech model is downloaded first. Then this one starts by itself.'
    case 'waiting_for_connection':
      return `No connection. The download goes on by itself when there is one${bytes ? ` (${downloadedGigabytes(model)})` : ''}.`
    case 'checking':
      return 'Checking the file. This takes about a minute.'
    default:
      return bytes ? `Downloading, ${downloadedGigabytes(model)}.` : 'Downloading.'
  }
}

// What the speech model (`speech/src/commands.rs`) does by itself, and what it can be asked.
import { invoke } from '@tauri-apps/api/core'

export interface Speech {
  modelHere: boolean
  modelBytes: number
  downloading: boolean
  downloadError: string | null
  /** The recording that is written now. */
  writing: string | null
  /** Of the download or the transcript, from 0 to 1. */
  progress: number
  /** The recordings whose transcript is done. */
  written: string[]
  /** The recordings whose transcript failed, each with a fixed word. */
  failed: Record<string, string>
}

export interface Transcript {
  done: boolean
  lines: { atS: number; text: string }[]
  recordingS: number
  speechS: number
  tookS: number
  memoryMb: number
}

const call = <T>(command: string, args?: Record<string, unknown>) => invoke<T>(`plugin:speech|${command}`, args)

export const speech = {
  state: () => call<Speech>('state'),
  download: () => call<null>('download'),
  transcript: (id: string) => call<Transcript | null>('transcript', { id }),
  again: (id: string) => call<null>('again', { id }),
}

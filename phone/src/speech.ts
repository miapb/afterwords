// What the speech model (`speech/src/commands.rs`) can do.
import { invoke } from '@tauri-apps/api/core'

export interface Written {
  id: string
  lines: { atS: number; text: string }[]
  recordingS: number
  speechS: number
  loadS: number
  tookS: number
  memoryMb: number
}

export interface Speech {
  modelHere: boolean
  modelBytes: number
  doing: 'download' | 'write' | null
  /** From 0 to 1. */
  progress: number
  error: string | null
  written: Written | null
}

const call = <T>(command: string, args?: Record<string, unknown>) => invoke<T>(`plugin:speech|${command}`, args)

export const speech = {
  state: () => call<Speech>('state'),
  download: () => call<null>('download'),
  write: (id: string) => call<null>('write', { id }),
}

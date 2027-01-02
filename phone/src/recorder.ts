// What the recorder (`recorder/src/commands.rs`) can do.
import { invoke } from '@tauri-apps/api/core'

export interface Status {
  state: 'idle' | 'recording' | 'paused'
  id: string | null
  duration_ms: number
  /** From 0 to 1. */
  level: number
  lost_ms: number
  mic_silent: boolean
  low_disk: boolean
}

export type End = 'stopped' | 'disk-full' | 'time-limit' | 'file-error' | 'closed'

export interface Recording {
  id: string
  /** Milliseconds since 1970. */
  started_at: number
  /** 16,000 in a second. */
  samples: number
  lost_ms: number
  gaps: { at_ms: number; ms: number; kind: 'lost' | 'paused' }[]
  end: End
}

export interface Player {
  id: string | null
  positionMs: number
}

const call = <T>(command: string, args?: Record<string, unknown>) => invoke<T>(`plugin:recorder|${command}`, args)

export const recorder = {
  status: () => call<Status>('status'),
  prepare: () => call<{ microphone: boolean; notifications: boolean }>('prepare'),
  start: () => call<string>('start'),
  resume: () => call<null>('resume'),
  stop: () => call<Recording>('stop'),
  list: () => call<Recording[]>('list'),
  remove: (id: string) => call<null>('remove', { id }),
  share: (id: string, name: string) => call<null>('share', { id, name }),
  shareLog: () => call<null>('share_log'),
  play: (id: string, fromMs: number) => call<null>('play', { id, fromMs }),
  stopPlaying: () => call<null>('stop_playing'),
  player: () => call<Player>('player'),
  openSettings: () => call<null>('open_settings'),
}

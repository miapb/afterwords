import { invoke } from '@tauri-apps/api/core'

/** What the phone's own recorder (`phone/recorder`) can do for the page. The service starts and stops it. */
const call = <T>(command: string, args?: Record<string, unknown>) => invoke<T>(`plugin:recorder|${command}`, args)

export interface Allowed {
  microphone: boolean
  notifications: boolean
}

/** Asks for the microphone and for notifications, the first time. */
export const askForMicrophone = () => call<Allowed>('prepare')

export const openPhoneSettings = () => call<null>('open_settings')

export const openPageOnPhone = (url: string) => call<null>('open_page', { url })

/** `level` is from 0 to 1. */
export const recorderStatus = () => call<{ state: 'idle' | 'recording' | 'paused'; level: number; mic_silent: boolean }>('status')

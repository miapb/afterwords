import { invoke, isTauri } from '@tauri-apps/api/core'
import { listen, type UnlistenFn } from '@tauri-apps/api/event'
import { isDesktop, isPhone } from '../lib/system'
import { openPageOnPhone } from '../phone/recorder'

export type ServiceStatus =
  | { state: 'starting' }
  | { state: 'running' }
  | { state: 'failed'; message: string; logDir: string }

export const getServiceStatus = () => invoke<ServiceStatus>('service_status')

export const restartService = () => invoke<undefined>('restart_service')

let restoring = false

/** The page shows data that is about to be replaced: nothing typed in it may be saved after the restart. */
export const isRestoring = () => restoring

/** A browser tab cannot start the service again. */
export const canRestartService = isDesktop

/** Starts the service again, which puts a prepared restore in place; the page then loads anew. */
export const restartToRestore = () => {
  restoring = true
  return invoke<undefined>('restart_to_restore').catch((error: unknown) => {
    restoring = false
    throw error
  })
}

/** The app goes nowhere by itself: a page of a known service opens in the person's browser. */
export const opensPages = isTauri

export const openPage = (page: string) => (isPhone() ? openPageOnPhone(page) : invoke<undefined>('open_page', { page }))

export const reloadPage = () => window.location.reload()

export const WIDGET_WINDOW = 'widget'

/** The window of the question about a call. */
export const QUESTION_WINDOW = 'question'

/** Makes the question's window as high as its text, in physical pixels; the shell keeps it on the screen. */
export const fitQuestion = (height: number) => invoke<undefined>('fit_question', { height }).catch(() => undefined)

/** Makes the recording widget's window as large as its page is drawn, such as with a large Text size in Windows. */
export const fitWidget = (scale: number) => invoke<undefined>('fit_widget', { scale }).catch(() => undefined)

/** From the recording widget: brings the main window forward. */
export const openMainWindow = () => invoke<undefined>('open_main').catch(() => undefined)

/** Only the desktop window has the system's folder dialog; a browser tab keeps the typed path. */
export const canPickFolder = isDesktop

/** The folder chosen in the system's folder dialog, opened at `start` when that exists; null when cancelled. */
export const pickFolder = (start: string | null) => invoke<string | null>('pick_folder', { start })

/** As for folders: only the desktop window has the system's file dialog. */
export const canPickFile = isDesktop

/** The audio file chosen in the system's file dialog; null when cancelled. */
export const pickAudioFile = () => invoke<string | null>('pick_audio_file')

/** Files dragged over or dropped on the desktop window; `paths` is empty except on a drop. */
export function onFileDrag(handler: (state: 'over' | 'left' | 'dropped', paths: string[]) => void): Promise<UnlistenFn> {
  const stops = [
    listen('tauri://drag-enter', () => handler('over', [])),
    listen('tauri://drag-leave', () => handler('left', [])),
    listen<{ paths: string[] }>('tauri://drag-drop', (event) => handler('dropped', event.payload.paths)),
  ]
  return Promise.all(stops).then((all) => () => all.forEach((stop) => stop()))
}

export function onServiceStatus(handler: (status: ServiceStatus) => void): Promise<UnlistenFn> {
  return listen<ServiceStatus>('service-status', (event) => handler(event.payload))
}

/** While quitting takes time the shell shows a message; null clears it. */
export function onShellBusy(handler: (message: string | null) => void): Promise<UnlistenFn> {
  return listen<string | null>('shell-busy', (event) => handler(event.payload))
}

/** Before quitting, the shell asks the page to save typed notes and waits for the answer to that request. */
export function answerFlushRequests(): Promise<UnlistenFn> {
  return listen<number>('flush-notes', (event) => {
    const id = event.payload
    const flush = window.meetingNotes?.flushNotes() ?? Promise.resolve(true)
    void flush
      .catch(() => false)
      .then((ok) => invoke('notes_flushed', { id, ok }))
      // The shell then asks the user, as for a page that did not answer.
      .catch(() => undefined)
  })
}

export type UpdateInfo =
  | { state: 'up_to_date'; current: string }
  | { state: 'available'; current: string; version: string; notes: string | null }

/** Only the installed desktop app updates itself; a browser tab has nothing to update. */
export const canUpdate = isDesktop

/** Asks GitHub for the latest release now; rejects with a sentence when GitHub cannot be reached. */
export const checkForUpdate = () => invoke<UpdateInfo>('check_for_update')

/** The update the shell's daily look found, or null. */
export const pendingUpdate = () => invoke<UpdateInfo | null>('pending_update')

/** Downloads the update, then closes the app as Quit does (asking first when needed) and installs it. */
export const installUpdate = () => invoke<undefined>('install_update')

export interface TestVersions {
  on: boolean
  /** The version of the app. */
  current: string
}

/** Whether the person also gets test versions. */
export const getTestVersions = () => invoke<TestVersions>('test_versions')

/** Saves the choice and gives the update that still waits; rejects with a sentence when it cannot be saved. */
export const setTestVersions = (on: boolean) => invoke<UpdateInfo | null>('set_test_versions', { on })

/** An update on its way: `percent` is null until the size of the download is known. */
export type UpdateProgress = { state: 'downloading'; percent: number | null } | { state: 'closing' }

/** How far the update has come, from the press until the app closes; null when it was given up. */
export function onUpdateProgress(handler: (progress: UpdateProgress | null) => void): Promise<UnlistenFn> {
  return listen<UpdateProgress | null>('update-progress', (event) => handler(event.payload))
}

export function onUpdateAvailable(handler: (info: UpdateInfo) => void): Promise<UnlistenFn> {
  return listen<UpdateInfo>('update-available', (event) => handler(event.payload))
}

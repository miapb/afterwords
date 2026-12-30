import { createContext, type ReactNode } from 'react'

/**
 * The side menu when it is not beside the page: an overlay in a narrow window, or folded away. `away`
 * is null while it is beside the page, where no button is needed to show it. `record` is the button that
 * starts a recording, which stands beside that button while the side menu is away.
 */
export const SidebarToggleContext = createContext<{
  open: boolean
  away: 'overlay' | 'folded' | null
  show: () => void
  record: ReactNode
}>({
  open: false,
  away: null,
  show: () => undefined,
  record: null,
})

export const SIDEBAR_ID = 'sidebar'
export const SIDEBAR_SHOW_ID = 'sidebar-show'
export const SIDE_TAGS_ID = 'side-tags'
export const SIDE_SETTINGS_ID = 'side-settings'
export const SIDEBAR_FOLD_ID = 'sidebar-fold'
export const SIDEBAR_FOLDED_KEY = 'meetingnotes.sidebarFolded'

/** Below this width the sidebar is an overlay behind a button. */
export const SIDEBAR_OVERLAY_QUERY = '(max-width: 819px)'

/** In the desktop window the side menu's one button sits in the title bar, outside the app's tree. */
export const TITLEBAR_SIDEBAR_ID = 'titlebar-sidebar'

export interface BarToggle {
  shown: boolean
  toggle: () => void
}

let barToggle: BarToggle | null = null
const listeners = new Set<() => void>()

/** Null takes the button away, as on the settings page, where the menu always stays. */
export function publishBarToggle(next: BarToggle | null) {
  if (barToggle?.shown === next?.shown && (barToggle === null) === (next === null)) return
  barToggle = next
  for (const listener of listeners) listener()
}

export function subscribeBarToggle(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export const readBarToggle = () => barToggle

let barSlot: HTMLElement | null = null
const slotListeners = new Set<() => void>()

/** The place after the menu button in the title bar, where the app puts New recording while the menu is away. */
export function publishBarSlot(next: HTMLElement | null) {
  barSlot = next
  for (const listener of slotListeners) listener()
}

export function subscribeBarSlot(listener: () => void) {
  slotListeners.add(listener)
  return () => slotListeners.delete(listener)
}

export const readBarSlot = () => barSlot

import { isTauri } from '@tauri-apps/api/core'

/** The app on a phone, made from the same source (`npm run build:phone`). A build for the PC leaves out what only it needs. */
export const isPhone = () => import.meta.env.VITE_PHONE === '1'

/** The app on a PC, in the window of its shell; not a browser tab and not the phone. */
export const isDesktop = () => isTauri() && !isPhone()

/** The system the desktop app runs on. A browser tab, as in development and the docs, reads as Windows. */
export const isLinux = () => isDesktop() && navigator.userAgent.includes('Linux')

const isAndroid = () => /android/i.test(navigator.userAgent)

/** Where keys are kept, as it reads after "Kept in". */
export const keyStore = () => {
  if (isPhone()) return isAndroid() ? "your phone's key store" : "your iPhone's keychain"
  return isLinux() ? "your desktop's password store" : 'Windows Credential Manager'
}

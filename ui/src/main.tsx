import { isTauri } from '@tauri-apps/api/core'
import { getCurrentWindow } from '@tauri-apps/api/window'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './app/App'
import { Providers } from './app/Providers'
import { CallQuestion } from './features/recording/CallQuestion'
import { RecordingWidget } from './features/recording/RecordingWidget'
import { PhoneStart } from './phone/PhoneStart'
import { keepClearOfTheBar } from './phone/recorder'
import { RecoveryGate } from './features/restore/RecoveryGate'
import { isDesktop, isPhone } from './lib/system'
import { ShellGate } from './shell/ShellGate'
import { QUESTION_WINDOW, WIDGET_WINDOW } from './shell/shell'
import { TitleBar } from './shell/TitleBar'
import frame from './shell/TitleBar.module.css'
import { WindowZoom } from './shell/WindowZoom'
import '@fontsource-variable/instrument-sans'
import './styles/tokens.css'
import './styles/global.css'
import './phone/phone.css'

async function main() {
  if (import.meta.env.MODE === 'mock') {
    const { startMockService } = await import('./mocks/browser')
    await startMockService()
  }
  const root = document.getElementById('root')
  if (!root) throw new Error('missing #root')
  const label = isDesktop() ? getCurrentWindow().label : ''
  const small = label === WIDGET_WINDOW ? <RecordingWidget /> : label === QUESTION_WINDOW ? <CallQuestion /> : null
  if (isPhone()) {
    document.documentElement.dataset.phone = ''
    if (isTauri()) keepClearOfTheBar()
  }
  if (small) document.documentElement.dataset.window = label
  createRoot(root).render(
    <StrictMode>
      <Providers>
        {small ??
          (isDesktop() ? (
            <div className={frame.window}>
              <TitleBar />
              <WindowZoom />
              <div className={frame.body}>
                <ShellGate>
                  <RecoveryGate>
                    <App />
                  </RecoveryGate>
                </ShellGate>
              </div>
            </div>
          ) : (
            <RecoveryGate>{isPhone() ? <PhoneStart><App /></PhoneStart> : <App />}</RecoveryGate>
          ))}
      </Providers>
    </StrictMode>,
  )
}

void main()

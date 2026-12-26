import { isTauri } from '@tauri-apps/api/core'
import { getCurrentWindow } from '@tauri-apps/api/window'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './app/App'
import { Providers } from './app/Providers'
import { RecordingWidget } from './features/recording/RecordingWidget'
import { RecoveryGate } from './features/restore/RecoveryGate'
import { ShellGate } from './shell/ShellGate'
import { WIDGET_WINDOW } from './shell/shell'
import { TitleBar } from './shell/TitleBar'
import frame from './shell/TitleBar.module.css'
import { WindowZoom } from './shell/WindowZoom'
import '@fontsource-variable/instrument-sans'
import './styles/tokens.css'
import './styles/global.css'

async function main() {
  if (import.meta.env.MODE === 'mock') {
    const { startMockService } = await import('./mocks/browser')
    await startMockService()
  }
  const root = document.getElementById('root')
  if (!root) throw new Error('missing #root')
  const widget = isTauri() && getCurrentWindow().label === WIDGET_WINDOW
  if (widget) document.documentElement.dataset.window = 'widget'
  createRoot(root).render(
    <StrictMode>
      <Providers>
        {widget ? (
          <RecordingWidget />
        ) : isTauri() ? (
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
          <RecoveryGate>
            <App />
          </RecoveryGate>
        )}
      </Providers>
    </StrictMode>,
  )
}

void main()

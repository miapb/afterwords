import { existsSync } from 'node:fs'
import { BrowserCall } from '../../rig/browser-call.ts'
import type { App } from '../../rig/app.ts'
import { expect, startRecording, stopRecording, test } from './record.ts'

const WINDOWS = process.platform === 'win32'
const FIREFOX = WINDOWS ? 'C:\\Program Files\\Mozilla Firefox\\firefox.exe' : '/usr/bin/firefox'

const program = async (app: App) => (await app.api<{ call: { program: string } | null }>('GET', '/events/state')).call?.program ?? null
/** A look every 3 seconds, and 10 or 15 seconds until it counts. */
const soon = { timeout: 30_000 }

const BROWSERS = [
  // Playwright's own Chromium has the same file name. GitHub's machines have the real one.
  { browser: process.env.GITHUB_ACTIONS ? 'chrome' : 'chromium', name: 'Google Chrome', here: true },
  { browser: 'msedge', name: 'Microsoft Edge', here: WINDOWS },
  { browser: FIREFOX, name: 'Firefox', here: existsSync(FIREFOX) },
]

for (const { browser, name, here } of BROWSERS) {
  test(`a call in ${name} is noticed, through a mute and beside a recording`, async ({ app, sound }) => {
    test.skip(!here, 'this browser is not on this machine')
    const call = await BrowserCall.open(browser, sound.env)
    try {
      expect(await program(app)).toBeNull()
      await call.do('join')
      await expect.poll(() => program(app), soon).toBe(name)

      await startRecording(app)
      await call.do('letGoOfMicrophone')
      // Longer than a program without sound is waited for.
      await app.page.waitForTimeout(20_000)
      expect(await program(app)).toBe(name)
      await call.do('takeMicrophone')

      await call.do('leave')
      // The recorder itself uses the microphone too, and is no call.
      await expect.poll(() => program(app), soon).toBeNull()
      await app.page.waitForTimeout(12_000)
      expect(await program(app)).toBeNull()
      await stopRecording(app)
      expect(app.log).not.toMatch(/Secret|Chrome|Chromium|Edge|Firefox/i)
    } finally {
      await call.close()
    }
  })
}

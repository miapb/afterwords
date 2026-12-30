import { existsSync } from 'node:fs'
import { BrowserCall } from '../../rig/browser-call.ts'
import type { App } from '../../rig/app.ts'
import { expect, startRecording, stopRecording, test } from './record.ts'

const WINDOWS = process.platform === 'win32'
const FIREFOX = WINDOWS ? 'C:\\Program Files\\Mozilla Firefox\\firefox.exe' : '/usr/bin/firefox'

interface State {
  call: { program: string } | null
  call_question: { kind: string; program: string } | null
}
const state = (app: App) => app.api<State>('GET', '/events/state')
const program = async (app: App) => (await state(app)).call?.program ?? null
const question = async (app: App) => {
  const asked = (await state(app)).call_question
  return asked && `${asked.kind}: ${asked.program}`
}
/** About a second until it counts as a call, and 15 seconds of silence until it is over. */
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
      expect(await question(app)).toBeNull()
      await call.do('takeMicrophone')
      // Long enough for a look: a call is in the recording once its microphone was used meanwhile.
      await app.page.waitForTimeout(5_000)

      await call.do('leave')
      // The recorder itself uses the microphone too, and is no call.
      await expect.poll(() => program(app), soon).toBeNull()
      await expect.poll(() => question(app), soon).toBe(`stop: ${name}`)
      await app.page.waitForTimeout(12_000)
      expect(await program(app)).toBeNull()
      expect(await question(app)).toBe(`stop: ${name}`)
      // The others are still there after all.
      await call.do('join')
      await expect.poll(() => question(app), soon).toBeNull()
      await call.do('leave')
      await expect.poll(() => question(app), soon).toBe(`stop: ${name}`)
      await stopRecording(app)
      await expect.poll(() => question(app), soon).toBeNull()
      expect(app.log).not.toMatch(/Secret|Chrome|Chromium|Edge|Firefox/i)
    } finally {
      await call.close()
    }
  })
}

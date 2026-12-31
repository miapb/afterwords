import type { App } from '../../rig/app.ts'
import { BrowserCall } from '../../rig/browser-call.ts'
import { InstalledApp, keptOffSharedScreens, windowInFront } from '../../rig/installed-app.ts'
import { expect, test } from '../recordings/record.ts'

/** About a second until it counts as a call, and 15 seconds of silence until it is over. */
const soon = { timeout: 30_000 }

const question = (app: App) => (app as InstalledApp).window('question')

async function asked(app: App) {
  await expect.poll(async () => (await question(app)) !== null, soon).toBe(true)
  return (await question(app))!
}
const gone = (app: App) => expect.poll(() => question(app), soon).toBeNull()

// Nobody is asked before the first meeting.
test.use({ start: 'meetings' })

test('a call is asked about when it starts and when it is over, in a small window that leaves the keyboard alone', async ({ app, sound }) => {
  const call = await BrowserCall.open('msedge', sound.env)
  try {
    await call.do('join')
    const joined = Date.now()
    await expect.poll(async () => (await question(app)) !== null, { timeout: 30_000, intervals: [50] }).toBe(true)
    const waited = Date.now() - joined
    console.log(`the question came ${waited} ms after the call started`)
    // One to two seconds on a PC. These machines are slower.
    expect(waited).toBeLessThan(5_000)
    // It was no call after all, such as a voice search: sooner than a real call is over.
    await call.do('leave')
    await expect.poll(() => question(app), { timeout: 10_000 }).toBeNull()

    await call.do('join')
    let page = await asked(app)
    await expect(page.getByRole('alertdialog', { name: 'Start recording with AfterWords?' })).toBeVisible()
    await expect(page.getByText('Microsoft Edge is using the microphone.')).toBeAttached()
    // Not document.hasFocus(): Playwright makes every page say yes.
    expect(windowInFront()).not.toBe('Start recording with AfterWords?')
    // It can have the title of a meeting.
    expect(keptOffSharedScreens('Start recording with AfterWords?')).toBe(true)
    // The window is as high as the question: nothing is cut off, and nothing empty is left below it.
    await expect.poll(() => page.evaluate(() => Math.abs(window.innerHeight - document.querySelector('[role=alertdialog]')!.parentElement!.offsetHeight))).toBeLessThan(2)

    await page.getByRole('button', { name: 'Not now' }).click()
    await gone(app)
    await call.do('letGoOfMicrophone')
    await call.do('takeMicrophone')
    await app.page.waitForTimeout(15_000)
    expect(await question(app)).toBeNull()

    // The next call is another one.
    await call.do('leave')
    await expect.poll(async () => (await app.api<{ call: unknown }>('GET', '/events/state')).call, soon).toBeNull()
    await call.do('join')
    page = await asked(app)
    await page.getByRole('button', { name: 'Start recording' }).click()
    await expect.poll(async () => (await app.api<{ active: boolean }>('GET', '/recording/status')).active, soon).toBe(true)
    await gone(app)
    // Long enough for a look: a call is in the recording once its microphone was used meanwhile (#508).
    await app.page.waitForTimeout(5_000)

    await call.do('leave')
    page = await asked(app)
    await expect(page.getByRole('alertdialog', { name: 'Stop recording?' })).toBeVisible()
    await expect(page.getByText('The call in Microsoft Edge seems to be over.')).toBeAttached()
    await page.getByRole('button', { name: 'Stop recording' }).click()
    await expect.poll(async () => (await app.api<{ active: boolean }>('GET', '/recording/status')).active, soon).toBe(false)
    await gone(app)
  } finally {
    await call.close()
  }
})

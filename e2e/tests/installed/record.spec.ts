import type { App } from '../../rig/app.ts'
import { powershell } from '../../rig/installed-app.ts'
import { judgeTrack } from '../../rig/judge.ts'
import { expect, finished, mix, startRecording, stopRecording, test, written } from '../recordings/record.ts'

const wait = (seconds: number) => new Promise((resolve) => setTimeout(resolve, seconds * 1000))
const status = (app: App) => app.api<{ state: string; mic_active: boolean; system_active: boolean }>('GET', '/recording/status')
const state = async (app: App) => (await status(app)).state

test('Record works while the app still looks for microphones', async ({ app, sound: _ }) => {
  // The page asks for this list when it opens, and that can take seconds. Looking and starting at the same
  // time ended the service now and then, so it is tried many times.
  const list = async () => {
    for (let time = 0; time < 5; time++) await app.api('GET', '/settings/devices')
  }
  for (let time = 0; time < 8; time++) {
    const [id] = await Promise.all([startRecording(app), list(), list()])
    expect(await status(app)).toMatchObject({ state: 'recording', mic_active: true, system_active: true })
    await Promise.all([stopRecording(app), list()])
    await finished(app, id)
  }
})

test.describe('without a network', () => {
  // As for everyone: what needs the network has to find out by itself that there is none.
  test.use({ env: { HF_HUB_OFFLINE: undefined } })
  // Also when the test runs out of time: GitHub hears nothing from a machine without a network.
  test.afterEach(() => void powershell(`Enable-NetAdapter -Name '*' -Confirm:$false`))

  test('Record, Pause and Stop work while the computer has no network', async ({ app, sound }) => {
    const { page } = app
    const { said, mic, system } = mix(app, 'call')
    const online = () => page.evaluate(() => navigator.onLine)
    expect(await online()).toBe(true)
    powershell(`Disable-NetAdapter -Name '*' -Confirm:$false`)
    await expect.poll(online, { timeout: 30_000 }).toBe(false)
    const id = await startRecording(app)
    const playing = await sound.play(mic, system)
    await wait(said[3]!.end)
    await page.getByRole('button', { name: 'Pause recording' }).click()
    await expect.poll(() => state(app)).toBe('paused')
    await page.getByRole('button', { name: 'Resume recording' }).click()
    await expect.poll(() => state(app)).toBe('recording')
    await stopRecording(app)
    await expect.poll(() => state(app)).not.toBe('recording')
    playing.stop()
    await finished(app, id)
    expect(await online()).toBe(false)
    const lines = await written(app, id)
    for (const track of ['mic', 'system'] as const) expect(judgeTrack(track, said.slice(0, 4), lines).lost, track).toBeLessThan(0.15)
  })
})

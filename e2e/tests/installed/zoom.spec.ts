import { powershell, type InstalledApp } from '../../rig/installed-app.ts'
import { expect, startRecording, test } from '../recordings/record.ts'

/** WIDTH in ui/src-tauri/src/widget.rs. */
const WIDGET_WIDTH = 320

// The size of the window itself: Playwright would keep one of its own in place.
test.use({ viewport: null, start: 'meetings' })

test('Ctrl with +, - and 0 changes the size, which is kept after Quit', async ({ app }) => {
  const installed = app as InstalledApp
  const width = () => app.page.evaluate(() => window.innerWidth)
  const normal = await width()
  const isAt = (zoom: number) => expect.poll(async () => Math.abs((await width()) - normal / zoom), { message: `at ${zoom}` }).toBeLessThan(2)

  await app.page.keyboard.press('Control+-')
  await expect(app.page.getByRole('status').filter({ hasText: 'Size 90%' })).toHaveCount(1)
  await isAt(0.9)
  await app.page.keyboard.press('Control+0')
  await isAt(1)
  await app.page.keyboard.press('Control++')
  await app.page.keyboard.press('Control+=')
  await expect(app.page.getByRole('status').filter({ hasText: 'Size 125%' })).toHaveCount(1)
  await isAt(1.25)

  await installed.restart()
  await isAt(1.25)
  await app.page.keyboard.press('Control+0')
  await isAt(1)
})

test('the small recording window keeps its size', async ({ app, sound: _ }) => {
  const { page } = app
  const scale = await page.evaluate(() => window.devicePixelRatio)
  // One step: GitHub's screen is 1024 wide, which has no room for 150 %, and hides the side menu at 125 %.
  await page.keyboard.press('Control++')
  await expect(page.getByRole('status').filter({ hasText: 'Size 110%' })).toHaveCount(1)
  await startRecording(app)
  await page.getByRole('button', { name: 'Minimize' }).click()
  const width = async () => (await (app as InstalledApp).window('widget'))?.evaluate(() => window.innerWidth * window.devicePixelRatio)
  // Not expect.poll: it gives up at the first error, and a window that still loads can't always be read.
  await expect(async () => expect(Math.abs((await width())! - WIDGET_WIDTH * scale)).toBeLessThan(2)).toPass({ timeout: 30_000 })
  await app.api('POST', '/recording/stop')
})

test.describe('with a large Text size in Windows', () => {
  const setTextSize = (percent: number) =>
    void powershell(`$key = 'HKCU:\\Software\\Microsoft\\Accessibility'; if (-not (Test-Path $key)) { New-Item $key | Out-Null }
      Set-ItemProperty $key TextScaleFactor ${percent} -Type DWord`)
  test.afterEach(() => setTextSize(100))

  for (const percent of [150, 225])
    test(`the small recording window shows all its buttons at ${percent}%`, async ({ app, sound: _ }) => {
      const installed = app as InstalledApp
      const ordinary = await app.page.evaluate(() => window.devicePixelRatio)
      await installed.restart(() => setTextSize(percent))
      // Or this test would not say anything.
      expect(await app.page.evaluate(() => window.devicePixelRatio)).toBeCloseTo((ordinary * percent) / 100, 1)
      await app.api('POST', '/recording/start', {})
      await app.page.getByRole('button', { name: 'Minimize' }).click()
      const cutOff = async () =>
        (await installed.window('widget'))?.evaluate(() =>
          [...document.querySelectorAll('button')]
            .filter((button) => {
              const { left, right, top, bottom } = button.getBoundingClientRect()
              return left < 0 || top < 0 || right > window.innerWidth || bottom > window.innerHeight
            })
            .map((button) => button.textContent || button.title),
        )
      await expect(async () => expect(await cutOff()).toEqual([])).toPass({ timeout: 30_000 })
      const widget = (await installed.window('widget'))!
      await expect(widget.getByRole('button', { name: 'Open AfterWords' })).toBeInViewport({ ratio: 1 })
      await widget.getByRole('button', { name: 'Stop' }).click()
      await expect.poll(async () => (await app.api<{ active: boolean }>('GET', '/recording/status')).active, { timeout: 30_000 }).toBe(false)
    })
})

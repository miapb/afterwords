import type { InstalledApp } from '../../rig/installed-app.ts'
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
  // One step: GitHub's screen is 1024 wide, which has no room for 150 %, and hides the side menu at 125 %.
  await page.keyboard.press('Control++')
  await expect(page.getByRole('status').filter({ hasText: 'Size 110%' })).toHaveCount(1)
  await startRecording(app)
  await page.getByRole('button', { name: 'Minimize' }).click()
  const widths = () => Promise.all(page.context().pages().filter((other) => other !== page).map((other) => other.evaluate(() => window.innerWidth)))
  // Not expect.poll: it gives up at the first error, and a window that still loads can't be read.
  await expect(async () => expect(await widths()).toEqual([WIDGET_WIDTH])).toPass({ timeout: 30_000 })
  await app.api('POST', '/recording/stop')
})

import type { InstalledApp } from '../../rig/installed-app.ts'
import { test } from '../recordings/record.ts'

const wait = (seconds: number) => new Promise((resolve) => setTimeout(resolve, seconds * 1000))

test('TRIAL Quit in the tray menu during a recording, many times', async ({ app, sound }) => {
  test.setTimeout(20 * 60_000)
  void sound
  const installed = app as InstalledApp
  await app.api('POST', '/recording/start', {})
  await wait(3)
  const lost = { old: 0, new: 0 }
  for (let i = 0; i < 40; i++)
    for (const way of ['old', 'new'] as const) {
      // The app looks at the recording every 1.5 seconds, so the menu opens at another moment each time.
      await wait(0.3 + (i % 10) * 0.15)
      const told = installed.desktop((way === 'old' ? 'tray-quit-old' : 'tray-quit') as 'tray-quit')
      let question = ''
      for (let look = 0; look < 4 && !question; look++) question = installed.desktop('question')
      if (question) installed.desktop('answer', '7')
      else lost[way]++
      console.log(`### ${i} ${way}: ${question ? 'asked' : 'LOST'} ${told}`)
    }
  console.log(`### lost: ${JSON.stringify(lost)}`)
})

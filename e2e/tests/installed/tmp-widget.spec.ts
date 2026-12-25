import { spawn } from 'node:child_process'
import { join } from 'node:path'
import { chromium } from '@playwright/test'
import type { InstalledApp } from '../../rig/installed-app.ts'
import { E2E } from '../../rig/paths.ts'
import { startRecording, test } from '../recordings/record.ts'

test('the small recording window shows what is behind it', async ({ app, sound: _ }) => {
  await startRecording(app)
  const script = join(E2E, 'windows', 'tmp-widget.ps1')
  try {
    const looking = spawn('powershell', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', script, String((app as InstalledApp).process), join(E2E, 'out', 'widget')], { stdio: 'inherit' })
    const ended = new Promise((resolve) => looking.on('exit', resolve))
    await new Promise((resolve) => setTimeout(resolve, 7000))
    const browser = await chromium.connectOverCDP('http://127.0.0.1:9333')
    for (const page of browser.contexts().flatMap((context) => context.pages())) {
      const told = await page.evaluate(() => JSON.stringify({ look: document.documentElement.dataset.window, seen: document.visibilityState, size: [innerWidth, innerHeight], text: document.body.innerText.slice(0, 80), pill: document.querySelector('main, [role=region], #root > *')?.outerHTML.slice(0, 300) }))
      console.log(`PAGE ${page.url()} ${told}`)
    }
    if ((await ended) !== 0) throw new Error('the look failed')
  } finally {
    await app.api('POST', '/recording/stop', {}).catch(() => undefined)
  }
})

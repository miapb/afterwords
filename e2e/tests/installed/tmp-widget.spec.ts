import { execFileSync } from 'node:child_process'
import { join } from 'node:path'
import type { InstalledApp } from '../../rig/installed-app.ts'
import { E2E } from '../../rig/paths.ts'
import { startRecording, test } from '../recordings/record.ts'

test('the small recording window shows what is behind it', async ({ app, sound: _ }) => {
  await startRecording(app)
  const script = join(E2E, 'windows', 'tmp-widget.ps1')
  try {
    execFileSync('powershell', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', script, String((app as InstalledApp).process), join(E2E, 'out', 'widget')], { stdio: 'inherit', timeout: 120_000 })
  } finally {
    await app.api('POST', '/recording/stop', {}).catch(() => undefined)
  }
})

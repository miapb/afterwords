import { execFile } from 'node:child_process'
import { join } from 'node:path'
import { promisify } from 'node:util'
import { E2E } from '../../rig/paths.ts'
import type { InstalledApp } from '../../rig/installed-app.ts'
import { test } from '../recordings/record.ts'

const run = promisify(execFile)
const wait = (seconds: number) => new Promise((resolve) => setTimeout(resolve, seconds * 1000))

test('TRIAL the tray menu while a recording starts or stops', async ({ app, sound }) => {
  test.setTimeout(10 * 60_000)
  void sound
  const installed = app as InstalledApp
  for (const change of [true, false, true, false, true, false, true]) {
    if (change && (await app.api<{ active: boolean }>('GET', '/recording/status')).active) {
      await app.api('POST', '/recording/stop')
      await wait(5)
    }
    const args = ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', join(E2E, 'windows', 'desktop.ps1'), 'tray-look', String(installed.process)]
    const look = run('powershell', args)
    await wait(5)
    if (change) await app.api('POST', '/recording/start', {})
    const { stdout } = await look
    await wait(3)
    const question = installed.desktop('question')
    console.log(`--- ${change ? 'a recording starts' : 'nothing changes'}\n${stdout}  question: ${JSON.stringify(question.slice(0, 60))}`)
    if (question) installed.desktop('answer', '7')
    await wait(3)
    console.log(installed.log.split('\n').filter((line) => line.includes('shell_lib')).slice(-4).join('\n'))
  }
})

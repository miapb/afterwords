import { join } from 'node:path'
import { expect, test } from '../../rig/app.ts'
import { powershell } from '../../rig/installed-app.ts'
import { MODELS } from '../../rig/paths.ts'
import { SMALL_SUMMARY_MODEL } from '../../rig/small-model.ts'

test.use({
  start: 'meetings',
  env: async ({}, use) => use({ MEETINGNOTES_SUMMARY_MODEL: join(MODELS, SMALL_SUMMARY_MODEL.file) }),
})

interface Summary {
  engine: string
  body_markdown: string
}
const running = () => powershell(`@(Get-Process llama-server -ErrorAction SilentlyContinue).Count`)

test('the app writes a summary with the program it brings, and ends it afterwards', async ({ app }) => {
  const { engines } = await app.api<{ engines: { name: string; usable: boolean }[] }>('GET', '/setup')
  expect(engines.find((engine) => engine.name === 'local')?.usable).toBe(true)

  await app.api('POST', '/meetings/1/summaries', { engine: 'local' })
  await expect.poll(running, { timeout: 60_000 }).toBe('1')
  const jobs = async () => (await app.api<{ jobs: unknown[] }>('GET', '/events/state')).jobs
  await expect.poll(jobs, { timeout: 8 * 60_000, intervals: [1000] }).toEqual([])
  const summary = await app.api<Summary>('GET', '/meetings/1/summary')
  expect(summary.engine).toBe('local')
  expect(summary.body_markdown.length).toBeGreaterThan(20)
  expect(running()).toBe('0')
})

test('the program does not outlive the service', async ({ app }) => {
  await app.api('POST', '/meetings/1/summaries', { engine: 'local' })
  await expect.poll(running, { timeout: 60_000 }).toBe('1')
  // Only the service is killed, so that nothing but Windows can end the program.
  const [program, service] = powershell(
    `$p = Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'"; "$($p.ProcessId) $($p.ParentProcessId)"`,
  ).split(' ')
  powershell(`Stop-Process -Force -Id ${service}`)
  const alive = () => powershell(`@(Get-Process -Id ${program} -ErrorAction SilentlyContinue).Count`)
  await expect.poll(alive, { timeout: 10_000 }).toBe('0')

  // The summary is written again after a restart, and the app can quit while that goes on (the end of the test).
  await app.crash()
  await expect.poll(running, { timeout: 60_000 }).toBe('1')
})

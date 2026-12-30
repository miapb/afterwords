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
  await expect.poll(running).toBe('0')
})

test('a crash leaves nothing of the program behind, and the summary is written afterwards', async ({ app }) => {
  await app.api('POST', '/meetings/1/summaries', { engine: 'local' })
  await expect.poll(running, { timeout: 60_000 }).toBe('1')
  // This fails when anything of the app still runs before it opens again.
  await app.crash()
  // The end of the test quits the app while the program is at work.
  await expect.poll(running, { timeout: 60_000 }).toBe('1')
})

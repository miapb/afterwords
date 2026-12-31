import { execFileSync } from 'node:child_process'
import { appendFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test } from '../../rig/app.ts'
import { E2E, PYTHON } from '../../rig/paths.ts'
import { finished, keep } from '../recordings/record.ts'
import { hour, judgeShops } from './meeting.ts'

const MODEL = process.env.SUMMARY_MODEL

test.use({ start: 'empty' })

// A free model needs hours for this without a graphics card, so the transcript is there from the start.
test('the summary of an hour', async ({ app }) => {
  test.skip(!MODEL, 'SUMMARY_MODEL names a model in Ollama')
  test.setTimeout(5.5 * 3600_000)
  const { folder, said } = hour(app)
  const id = Number(execFileSync(PYTHON, [join(E2E, 'scenes', 'written.py'), app.data, join(folder, 'said.json')], { encoding: 'utf8' }))
  await app.api('PATCH', '/settings', { ollama_url: 'http://127.0.0.1:11434', ollama_model: MODEL })
  await app.api('POST', `/meetings/${id}/summaries`, { engine: 'ollama' })
  const { meeting, summary, timings } = await finished(app, id, 5.4 * 60)
  const text = summary?.body_markdown ?? ''
  console.log(`${meeting.title}\n\n${text}`)
  const minutes = Math.round((timings.find((one) => one.step === 'summarize')?.seconds ?? 0) / 60)
  const shops = judgeShops(said, text)
  keep({ minutes, shops })
  const table = `\n| Summary took | Shops of the first third | of the second | of the last |\n| --- | --- | --- | --- |\n| ${minutes} min | ${shops.join(' | ')} |\n`
  console.log(table)
  if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, table)
  expect.soft(text.length, 'characters in the summary').toBeGreaterThan(200)
})

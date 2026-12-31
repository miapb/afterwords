import { execFileSync } from 'node:child_process'
import { join } from 'node:path'
import { expect } from '../../rig/app.ts'
import { E2E, PYTHON } from '../../rig/paths.ts'
import { finished, test, written } from '../recordings/record.ts'

const LANGUAGE = process.env.HOUR_LANGUAGE ?? 'en'

test('the summary of an hour from a file', async ({ app }) => {
  test.setTimeout(5.75 * 3600_000)
  const folder = join(app.folder, 'hour')
  execFileSync(PYTHON, [join(E2E, 'scenes', 'hour.py'), LANGUAGE, folder, ...(process.env.HOUR_SHOPS ? ['--shops', process.env.HOUR_SHOPS] : [])], { stdio: 'inherit' })
  const file = join(folder, 'hour.wav')
  execFileSync(PYTHON, ['-c', `
import numpy as np, soundfile as sf
a, r = sf.read(r"${join(folder, 'mic.flac')}", dtype="float32", always_2d=True); b, _ = sf.read(r"${join(folder, 'system.flac')}", dtype="float32", always_2d=True)
n = min(len(a), len(b)); sf.write(r"${file}", np.clip(a[:n, 0] + b[:n, 0], -1, 1), r, "PCM_16")`], { stdio: 'inherit' })
  await app.api('PATCH', '/settings', { default_engine: 'ollama', ollama_url: 'http://127.0.0.1:11434', ollama_model: process.env.SUMMARY_MODEL })
  const started = Date.now()
  const { id } = await app.api<{ id: number }>('POST', '/meetings/import', { path: file, title: null })
  const log = setInterval(() => {
    const lines = app.log.split('\n').filter((line) => /ollama|worker process|cut|summar/i.test(line))
    console.log(`${Math.round((Date.now() - started) / 60_000)} min: ${lines.length} lines, last: ${lines.at(-1)?.slice(0, 250) ?? ''}`)
  }, 300_000)
  try {
    const { meeting, summary, timings } = await finished(app, id, 5.6 * 60)
    console.log(JSON.stringify({ minutes: (Date.now() - started) / 60_000, timings }))
    console.log(`${meeting.title}\n\n${summary?.body_markdown ?? ''}`)
    expect(summary?.body_markdown ?? '').not.toBe('')
  } finally {
    clearInterval(log)
    console.log((await written(app, id)).length, 'lines')
    console.log(app.log.split('\n').filter((line) => /ollama|worker process|pipeline|jobqueue|summar|ANSWER|ERROR|WARNING/i.test(line) && !line.includes('uvicorn.access')).join('\n').slice(-200_000))
  }
})

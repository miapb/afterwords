import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { once } from 'node:events'
import { existsSync, mkdirSync, symlinkSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test } from '@playwright/test'
import { INSTALLED, MODELS, OUT, PYTHON } from '../../rig/paths.ts'
import { SMALL_MODEL, SMALL_SUMMARY_MODEL } from '../../rig/small-model.ts'

const DOWNLOADS = [
  { name: 'speech model', command: ['speech-model'], settings: {} },
  { name: 'small speech model', command: ['speech-model'], settings: SMALL_MODEL },
  { name: 'speaker models', command: ['speakers', 'download'], settings: {} },
]

for (const { name, command, settings } of DOWNLOADS)
  test(`the ${name} can be used`, async () => {
    test.setTimeout(20 * 60_000)
    const data = join(OUT, 'model-download')
    for (const folder of [data, MODELS]) mkdirSync(folder, { recursive: true })
    writeFileSync(join(data, 'settings.json'), JSON.stringify(settings))
    if (!existsSync(join(data, 'models'))) symlinkSync(MODELS, join(data, 'models'), 'junction')
    // The download of the speech model stops when nobody holds its input open, so it never goes on after the tests.
    const download = spawn(PYTHON, ['-m', 'meetingnotes.cli', ...command], {
      env: { ...process.env, MEETINGNOTES_DATA_DIR: data },
      stdio: ['pipe', 'inherit', 'inherit'],
    })
    expect((await once(download, 'exit'))[0]).toBe(0)
  })

// Only the installed app has the program that runs it.
if (INSTALLED)
  test('the small summary model can be used', async () => {
    test.setTimeout(10 * 60_000)
    const file = join(MODELS, SMALL_SUMMARY_MODEL.file)
    if (existsSync(file)) return
    const answer = await fetch(SMALL_SUMMARY_MODEL.url)
    expect(answer.status).toBe(200)
    const model = Buffer.from(await answer.arrayBuffer())
    expect(createHash('sha256').update(model).digest('hex')).toBe(SMALL_SUMMARY_MODEL.sha256)
    mkdirSync(MODELS, { recursive: true })
    writeFileSync(file, model)
  })

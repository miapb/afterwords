import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { existsSync, mkdirSync, symlinkSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test } from '@playwright/test'
import { MODELS, OUT, PYTHON } from '../../rig/paths.ts'

for (const [name, ...command] of [['speech model', 'speech-model'], ['speaker models', 'speakers', 'download']] as const)
  test(`the ${name} can be used`, async () => {
    test.setTimeout(20 * 60_000)
    const data = join(OUT, 'model-download')
    for (const folder of [data, MODELS]) mkdirSync(folder, { recursive: true })
    if (!existsSync(join(data, 'models'))) symlinkSync(MODELS, join(data, 'models'), 'junction')
    // The download of the speech model stops when nobody holds its input open, so it never goes on after the tests.
    const download = spawn(PYTHON, ['-m', 'meetingnotes.cli', ...command], {
      env: { ...process.env, MEETINGNOTES_DATA_DIR: data },
      stdio: ['pipe', 'inherit', 'inherit'],
    })
    expect((await once(download, 'exit'))[0]).toBe(0)
  })

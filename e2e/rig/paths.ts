import { existsSync } from 'node:fs'
import { join } from 'node:path'

export const REPO = join(import.meta.dirname, '..', '..')
export const E2E = join(REPO, 'e2e')
export const OUT = join(E2E, 'out')
export const DIST = process.env.E2E_UI ?? join(REPO, 'ui', 'dist')
/** A data folder with the invented meetings of seed.py; every test gets a copy. */
export const SEEDED = join(OUT, 'seeded')

/** The speech and speaker models that the app downloads once; all tests share them. */
export const MODELS = join(OUT, 'models')

/** The folder of the installed app to test, or nothing to test the source in a plain browser. */
export const INSTALLED = process.env.E2E_INSTALLED ?? ''

/** The Python that runs the service: the installed app's own, or that of `uv sync` in service/. */
export const PYTHON = INSTALLED
  ? join(INSTALLED, 'runtime', 'python.exe')
  : join(REPO, 'service', '.venv', ...(process.platform === 'win32' ? ['Scripts', 'python.exe'] : ['bin', 'python']))

export function need(path: string, how: string) {
  if (!existsSync(path)) throw new Error(`${path} is missing: ${how}`)
}

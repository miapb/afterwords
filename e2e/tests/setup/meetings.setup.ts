import { execFileSync } from 'node:child_process'
import { rmSync } from 'node:fs'
import { join } from 'node:path'
import { test } from '@playwright/test'
import { E2E, PYTHON, SEEDED } from '../../rig/paths.ts'

test('the invented meetings are made', () => {
  rmSync(SEEDED, { recursive: true, force: true })
  execFileSync(PYTHON, [join(E2E, 'rig', 'seed.py'), SEEDED], { stdio: 'inherit' })
})

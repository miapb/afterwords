import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { test } from 'node:test'
import { changedParts } from './changed-parts.mjs'

const parts = (...files) => Object.entries(changedParts(files)).filter(([, changed]) => changed).map(([part]) => part)
const ALL = ['service', 'ui', 'shell', 'app']

test('a change in one part leaves out the checks that never see it', () => {
  assert.deepEqual(parts('service/src/meetingnotes/api.py', 'changelog.d/1-x.fixed.md'), ['service', 'app'])
  assert.deepEqual(parts('ui/src/app/App.tsx'), ['ui', 'shell', 'app'])
  assert.deepEqual(parts('ui/src-tauri/src/main.rs'), ['ui', 'shell'])
  assert.deepEqual(parts('e2e/rig/app.ts'), ['app'])
  assert.deepEqual(parts('quality/RESULTS.md'), ['service'])
  assert.deepEqual(parts('GUIDE.md', 'site/guide.html'), ['ui'])
  assert.deepEqual(parts('packaging/linux/build.sh', '.github/workflows/release.yml', 'README.md'), [])
})

test('files that parts share count for each of them', () => {
  assert.deepEqual(parts('service/openapi.json'), ['service', 'ui', 'app'])
  assert.deepEqual(parts('service/section-names.json'), ['service', 'ui', 'app'])
  assert.deepEqual(parts('CHANGELOG.md'), ['ui', 'app'])
})

test('everything is checked when these checks change, or something nobody thought of', () => {
  const files = ['.github/workflows/ci.yml', '.github/actions/ubuntu-packages/action.yml', 'packaging/changed-parts.mjs', '.gitattributes', 'new/thing.txt', 'service.txt']
  for (const file of files) assert.deepEqual(parts('README.md', file), ALL, file)
  assert.deepEqual(parts(), ALL)
})

test('writes what the workflow reads', () => {
  const written = execFileSync(process.execPath, ['packaging/changed-parts.mjs'], { input: 'GUIDE.md\n', encoding: 'utf8' })
  assert.equal(written, 'service=false\nui=true\nshell=false\napp=false\n')
})

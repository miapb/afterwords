import assert from 'node:assert/strict'
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { checkVersion, writeVersion } from './test-version.mjs'

const REPO = fileURLToPath(new URL('..', import.meta.url))
const APP_FILES = ['ui/package.json', 'ui/package-lock.json', 'ui/src-tauri/tauri.conf.json', 'ui/src-tauri/Cargo.toml', 'ui/src-tauri/Cargo.lock']

test('takes only the number of a test version', () => {
  checkVersion('0.5.0-beta.1', [])
  for (const wrong of ['0.5.0', 'v0.5.0-beta.1', '0.5.0-beta', '0.5.0-beta.0', '0.5.0-beta.01', '0.5.0-rc.1', '0.5-beta.1', '0.5.0-beta.1 ', '']) {
    assert.throws(() => checkVersion(wrong, []), /not the number of a test version/, wrong)
  }
})

test('takes only a number that is higher than all before it', () => {
  const before = ['v0.1.0', 'v0.4.0', 'v0.4.10', 'v0.5.0-beta.2', 'v0.5.0-beta.9', 'some-other-tag']
  for (const right of ['0.5.0-beta.10', '0.5.1-beta.1', '1.0.0-beta.1']) checkVersion(right, before)
  for (const low of ['0.5.0-beta.9', '0.5.0-beta.3', '0.4.10-beta.1', '0.4.9-beta.1', '0.0.9-beta.1']) {
    assert.throws(() => checkVersion(low, before), /not higher than/, low)
  }
  // Once the finished version is out, its test versions are over.
  assert.throws(() => checkVersion('0.5.0-beta.10', [...before, 'v0.5.0']), /not higher than v0\.5\.0,/)
})

test('writes the number and the notes into this repository as it is now', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'test-version-'))
  t.after(() => rmSync(root, { recursive: true }))
  for (const file of [...APP_FILES, 'CHANGELOG.md']) cpSync(join(REPO, file), join(root, file))
  mkdirSync(join(root, 'changelog.d'))
  writeFileSync(join(root, 'changelog.d/1-new.added.md'), 'New.')
  const read = (file) => readFileSync(join(root, file), 'utf8')
  const lockBefore = read('ui/src-tauri/Cargo.lock').split('\n')

  writeVersion(root, '99.0.0-beta.3', '2027-01-15')

  for (const file of ['ui/package.json', 'ui/package-lock.json', 'ui/src-tauri/tauri.conf.json']) {
    assert.equal(JSON.parse(read(file)).version, '99.0.0-beta.3', file)
  }
  assert.equal(JSON.parse(read('ui/package-lock.json')).packages[''].version, '99.0.0-beta.3')
  assert.match(read('ui/src-tauri/Cargo.toml'), /^version = "99\.0\.0-beta\.3"$/m)
  const lock = read('ui/src-tauri/Cargo.lock').split('\n')
  const changed = lock.flatMap((line, i) => (line === lockBefore[i] ? [] : [i]))
  assert.equal(changed.length, 1)
  assert.equal(lock[changed[0] - 1], 'name = "meetingnotes-shell"')
  assert.match(read('CHANGELOG.md'), /## \[99\.0\.0-beta\.3\] - 2027-01-15\n\n### Added\n\n- New\.\n/)
  // Nothing in changelog.d/ is taken away: it still waits for the release.
  assert.equal(read('changelog.d/1-new.added.md'), 'New.')
})

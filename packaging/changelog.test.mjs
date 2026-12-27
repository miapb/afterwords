import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { readEntries, release } from './changelog.mjs'

const CHANGELOG = `# Changelog

## [Unreleased]

## [0.3.0] - 2026-12-23

### Added

- Old.

[Unreleased]: https://example.com/compare/v0.3.0...HEAD
[0.3.0]: https://example.com/compare/v0.2.0...v0.3.0
`

function withFiles(t, files) {
  const folder = mkdtempSync(join(tmpdir(), 'changelog-'))
  t.after(() => rmSync(folder, { recursive: true }))
  for (const [name, text] of Object.entries(files)) writeFileSync(join(folder, name), text)
  return folder
}

test('gathers the entries by kind and issue number, and moves the links', (t) => {
  const folder = withFiles(t, {
    'README.md': '# Not an entry\n',
    '100-late.fixed.md': 'Late.\n',
    '9-early.fixed.md': 'Early,\r\non two lines.\r\n',
    'no-issue.added.md': 'New.\n',
  })
  assert.equal(
    release(CHANGELOG, readEntries(folder), '0.4.0', '2027-01-15'),
    `# Changelog

## [Unreleased]

## [0.4.0] - 2027-01-15

### Added

- New.

### Fixed

- Early,
  on two lines.
- Late.

## [0.3.0] - 2026-12-23

### Added

- Old.

[Unreleased]: https://example.com/compare/v0.4.0...HEAD
[0.4.0]: https://example.com/compare/v0.3.0...v0.4.0
[0.3.0]: https://example.com/compare/v0.2.0...v0.3.0
`,
  )
})

test('keeps what was written under Unreleased by hand', () => {
  const byHand = CHANGELOG.replace('## [Unreleased]\n', '## [Unreleased]\n\n### Fixed\n\n- By hand.\n')
  const entry = { heading: 'Fixed', text: 'From a file.' }
  assert.match(release(byHand, [entry], '0.4.0', '2027-01-15'), /### Fixed\n\n- By hand\.\n- From a file\.\n\n## \[0\.3\.0\]/)
})

test('refuses names and texts that would not fit, all at once', (t) => {
  const folder = withFiles(t, {
    'Bad name.added.md': 'Text.',
    'typo.fix.md': 'Text.',
    'empty.fixed.md': '\n',
    'dash.fixed.md': '- Text.',
    'two.fixed.md': 'Text.\n- More.',
  })
  assert.throws(
    () => readEntries(folder),
    (error) => error.message.split('\n').length === 5,
  )
})

test('keeps the paragraphs and code of an entry inside its bullet', (t) => {
  const text = 'One.\n\n```\n- a line of code\n```'
  const folder = withFiles(t, { 'code.added.md': text })
  assert.match(
    release(CHANGELOG, readEntries(folder), '0.4.0', '2027-01-15'),
    /- One\.\n\n {2}```\n {2}- a line of code\n {2}```\n/,
  )
})

test('the command makes the section and removes the files, also through a linked folder', (t) => {
  const root = withFiles(t, { 'CHANGELOG.md': CHANGELOG })
  for (const folder of ['packaging', 'changelog.d']) mkdirSync(join(root, folder))
  copyFileSync(fileURLToPath(new URL('changelog.mjs', import.meta.url)), join(root, 'packaging/changelog.mjs'))
  writeFileSync(join(root, 'changelog.d/README.md'), 'Stays.')
  writeFileSync(join(root, 'changelog.d/7-new.added.md'), 'New.')
  symlinkSync(join(root, 'packaging'), join(root, 'linked'), 'junction')
  const run = (...args) => spawnSync(process.execPath, [join(root, 'linked/changelog.mjs'), ...args]).status

  assert.equal(run('nonsense'), 1)
  assert.equal(run('check'), 0)
  assert.equal(run('release', '0.4.0-beta.1', '2027-01-15'), 1)
  assert.equal(existsSync(join(root, 'changelog.d/7-new.added.md')), true)
  assert.equal(run('release', '0.4.0', '2027-01-15'), 0)
  assert.match(readFileSync(join(root, 'CHANGELOG.md'), 'utf8'), /## \[0\.4\.0\] - 2027-01-15\n\n### Added\n\n- New\.\n/)
  assert.equal(existsSync(join(root, 'changelog.d/7-new.added.md')), false)
  assert.equal(existsSync(join(root, 'changelog.d/README.md')), true)
})

test('refuses a version that is there already, a wrong one, and an empty release', () => {
  const entry = { heading: 'Added', text: 'New.' }
  assert.throws(() => release(CHANGELOG, [entry], '0.3.0', '2027-01-15'), /already has/)
  assert.throws(() => release(CHANGELOG, [entry], 'v0.4', '2027-01-15'), /not a version/)
  assert.throws(() => release(CHANGELOG.replace('[Unreleased]: ', '[Other]: '), [entry], '0.4.0', '2027-01-15'), /link/)
  assert.throws(() => release(CHANGELOG, [], '0.4.0', '2027-01-15'), /nothing to release/)
})

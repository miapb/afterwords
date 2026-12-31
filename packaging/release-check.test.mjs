import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { calls, isReady, judge, page, PARTS, read } from './release-check.mjs'

const job = (name, conclusion = 'success') => ({ name, conclusion, html_url: `https://example.com/${encodeURIComponent(name)}` })
const GREEN = [
  job('Installed Windows app / build / installer'),
  job('Installed Windows app / test (calls)'),
  job('Test recordings / recordings (phone-sv)'),
  job('Linux app / appimage'),
  job('Test summaries / count'),
  // This one, while it asks.
  job('Ready for a release', null),
]
const written = (language) => ({
  language: { spoken: language, written: language },
  people: { heard: 3, there: 3 },
  lost: { mic: 0, system: 0.047 },
  summary: { language, title: `Market | ${language}`, decisions: '3 of 3', tasks: '4 of 4', owners: 4 },
})
const all = () => Object.fromEntries(['no', 'en', 'sv', 'da', 'de', 'fr', 'nl'].map((language) => [`phone-${language}`, written(language)]))

test('is ready when every part is green', () => {
  assert.ok(isReady(judge(GREEN), all(), all()))
  assert.match(page(judge(GREEN), all(), all()), /^# Ready for a release\n/)
})

test('is not ready when a job is anything but green, and links to it', () => {
  for (const conclusion of ['failure', 'cancelled', 'timed_out', 'skipped', null]) {
    const parts = judge([...GREEN, job('Test recordings / recordings (calls)', conclusion)])
    assert.ok(!isReady(parts, all(), all()), String(conclusion))
    const text = page(parts, all(), all())
    assert.match(text, /^# Not ready for a release\n/)
    assert.ok(text.includes('| Test recordings | 1 | [recordings (calls)](https://example.com/'), text)
  }
})

test('is not ready when a part did not run', () => {
  for (const part of PARTS) {
    const parts = judge(GREEN.filter(({ name }) => !name.startsWith(part)))
    assert.ok(!isReady(parts, all(), all()), part)
    assert.ok(page(parts, all(), all()).includes(`| ${part} | 0 | **did not run** |`))
  }
})

test('is not ready when a language kept no numbers, on GitHub or in the installed app', () => {
  const some = all()
  delete some['phone-sv']
  assert.ok(!isReady(judge(GREEN), some, all()))
  assert.ok(!isReady(judge(GREEN), all(), some))
  assert.ok(!isReady(judge(GREEN), {}, {}))
})

test('shows every language side by side, and says what is wrong or missing', () => {
  const recordings = all()
  recordings['phone-da'].language.written = 'no'
  recordings['phone-de'].people.heard = 2
  delete recordings['phone-sv'].summary
  const windows = all()
  delete windows['phone-en']
  const rows = calls(recordings, windows).split('\n')
  assert.equal(rows[0], '| The same call in | Norwegian | English | Swedish | Danish | German | French | Dutch |')
  assert.ok(rows.includes('| Language of the transcript | no | en | sv | **no** and not da | de | fr | nl |'))
  assert.ok(rows.includes('| People | 3 | 3 | 3 | 3 | **2** and not 3 | 3 | 3 |'))
  assert.ok(rows.includes('| Words lost: microphone, computer | 0 %, 5 % | 0 %, 5 % | 0 %, 5 % | 0 %, 5 % | 0 %, 5 % | 0 %, 5 % | 0 %, 5 % |'))
  assert.ok(rows.includes('| Title | Market   no | Market   en | **no answer** | Market   da | Market   de | Market   fr | Market   nl |'))
  assert.ok(rows.includes('| Installed on Windows: people | 3 | **no answer** | 3 | 3 | 3 | 3 | 3 |'))
})

test('reads what each job kept, and nothing when no job kept anything', (t) => {
  const folder = mkdtempSync(join(tmpdir(), 'release-check-'))
  t.after(() => rmSync(folder, { recursive: true }))
  for (const [name, language] of [['numbers-recordings-phone-no', 'no'], ['numbers-windows-phone', 'da']]) {
    mkdirSync(join(folder, name))
    writeFileSync(join(folder, name, `phone-${language}.json`), JSON.stringify(written(language)))
  }
  assert.deepEqual(read(folder, 'recordings'), { 'phone-no': written('no') })
  assert.deepEqual(read(folder, 'windows'), { 'phone-da': written('da') })
  assert.deepEqual(read(join(folder, 'none'), 'windows'), {})
})

test('knows the parts of the workflow by the names they have there', () => {
  const workflow = readFileSync(new URL('../.github/workflows/release-check.yml', import.meta.url), 'utf8')
  const names = [...workflow.matchAll(/^    name: (.+)\n    uses:/gm)].map(([, name]) => name)
  assert.deepEqual(names, PARTS)
})

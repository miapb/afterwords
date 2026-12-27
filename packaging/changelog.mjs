// Gathers the entries in changelog.d/ into CHANGELOG.md. See changelog.d/README.md.
//
//   node packaging/changelog.mjs check                 checks the entries
//   node packaging/changelog.mjs release 0.4.0 [date]  makes the section for a version, removes the files
//
// The date is today's unless given, as 2027-01-15.
import { readdirSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const HEADINGS = ['Added', 'Changed', 'Deprecated', 'Removed', 'Fixed', 'Security']
const NAME = /^(?:(\d+)-)?[a-z0-9]+(?:-[a-z0-9]+)*\.([a-z]+)\.md$/

/** Reads the entries, sorted by issue number and name. Throws one error that lists every problem. */
export function readEntries(folder) {
  const problems = []
  const entries = []
  for (const name of readdirSync(folder)) {
    if (name === 'README.md') continue
    const [, issue, kind] = NAME.exec(name) ?? []
    const heading = HEADINGS.find((h) => h.toLowerCase() === kind)
    const text = readFileSync(join(folder, name), 'utf8').replaceAll('\r\n', '\n').trim()
    if (!heading) problems.push(`${name}: the name must look like 88-rename-series.added.md`)
    else if (!text) problems.push(`${name}: the file is empty`)
    else if (/^(#{1,6}|[-*+]|\d+\.)\s/m.test(text.replace(/^```[^]*?^```/gm, '')))
      problems.push(`${name}: write one entry, without a dash or a heading`)
    else entries.push({ name, heading, text, issue: Number(issue ?? Infinity) })
  }
  if (problems.length > 0) throw new Error(problems.join('\n'))
  return entries.sort((a, b) => (a.issue === b.issue ? (a.name < b.name ? -1 : 1) : a.issue - b.issue))
}

function bullet(text) {
  return `- ${text}`.replace(/\n(?=[^\n])/g, '\n  ')
}

/** The changelog with the entries, and what stood under Unreleased, in a section for the version. */
export function release(changelog, entries, version, date) {
  if (!/^\d+\.\d+\.\d+(-beta\.\d+)?$/.test(version)) throw new Error(`${version} is not a version such as 0.4.0`)
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) throw new Error(`${date} is not a date such as 2027-01-15`)
  if (changelog.includes(`\n## [${version}]`)) throw new Error(`CHANGELOG.md already has ${version}`)
  const start = '## [Unreleased]\n'
  const from = changelog.indexOf(start)
  if (from < 0) throw new Error('CHANGELOG.md has no "## [Unreleased]"')
  const rest = changelog.slice(from + start.length)
  const next = rest.search(/^(## |\[.+\]: )/m)
  const waiting = next < 0 ? rest : rest.slice(0, next)
  const after = next < 0 ? '' : rest.slice(next)

  const sections = new Map(HEADINGS.map((h) => [h, []]))
  const [before, ...parts] = waiting.split(/^### /m)
  if (before.trim()) throw new Error('There is text under Unreleased that is not under a "### " heading')
  for (const part of parts) {
    const end = part.indexOf('\n')
    const heading = part.slice(0, end).trim()
    if (!sections.has(heading)) throw new Error(`Unreleased has an unknown heading: ${heading}`)
    if (part.slice(end).trim()) sections.get(heading).push(part.slice(end).trim())
  }
  for (const entry of entries) sections.get(entry.heading).push(bullet(entry.text))

  const body = [...sections]
    .filter(([, items]) => items.length > 0)
    .map(([heading, items]) => `### ${heading}\n\n${items.join('\n')}\n`)
    .join('\n')
  if (!body) throw new Error('There is nothing to release')

  const unreleased = /^\[Unreleased\]: (.+\/compare\/)(v.+)\.\.\.HEAD$/m
  if (!unreleased.test(after)) throw new Error('CHANGELOG.md has no "[Unreleased]: " link at the end')
  const links = after.replace(
    unreleased,
    `[Unreleased]: $1v${version}...HEAD\n[${version}]: $1$2...v${version}`,
  )
  return `${changelog.slice(0, from)}${start}\n## [${version}] - ${date}\n\n${body}\n${links}`
}

/** The date where the release is made, as 2027-01-15. */
export function today() {
  const now = new Date()
  return [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((n) => String(n).padStart(2, '0')).join('-')
}

function main([command, version, date = today()]) {
  const root = fileURLToPath(new URL('..', import.meta.url))
  const folder = join(root, 'changelog.d')
  const file = join(root, 'CHANGELOG.md')
  if (command === 'check') {
    console.log(`Changelog entries checked: ${readEntries(folder).length}`)
  } else if (command === 'release' && version) {
    // Only the copy that a test version is built from has a section for it (test-version.mjs).
    if (version.includes('-')) throw new Error(`${version} is a test version. Start Actions > Test version for that`)
    const entries = readEntries(folder)
    writeFileSync(file, release(readFileSync(file, 'utf8').replaceAll('\r\n', '\n'), entries, version, date))
    for (const entry of entries) rmSync(join(folder, entry.name))
    console.log(`CHANGELOG.md has ${version}. Entries taken from changelog.d/: ${entries.length}`)
  } else {
    throw new Error('Use: changelog.mjs check, or changelog.mjs release <version> [date]')
  }
}

if (process.argv[1] && realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url))) {
  try {
    main(process.argv.slice(2))
  } catch (error) {
    console.error(error.message)
    process.exit(1)
  }
}

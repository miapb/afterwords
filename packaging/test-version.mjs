// Writes the number and the notes of a test version into the files it is built from.
//
//   node packaging/test-version.mjs 0.5.0-beta.1 [versions or tags that exist already...]
//
// Only for the copy that the workflow Test version builds: none of it is committed. The notes are what waits
// in changelog.d/. It stops when the number is not that of a test version, or is not higher than all the others.
import { readFileSync, realpathSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { readEntries, release, today } from './changelog.mjs'

/** The parts of a version by weight. A test version comes before the finished version with the same number. */
function parts(version) {
  const found = /^v?(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?$/.exec(version)
  return found && [Number(found[1]), Number(found[2]), Number(found[3]), Number(found[4] ?? Infinity)]
}

function isHigher(version, than) {
  const [a, b] = [parts(version), parts(than)]
  const at = a.findIndex((n, i) => n !== b[i])
  return at >= 0 && a[at] > b[at]
}

/** Throws unless this can be the number of the next test version. */
export function checkVersion(version, existing) {
  if (!/^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)-beta\.[1-9]\d*$/.test(version)) {
    throw new Error(`${version} is not the number of a test version, such as 0.5.0-beta.1`)
  }
  const inTheWay = existing.find((other) => parts(other) && !isHigher(version, other))
  if (inTheWay) throw new Error(`${version} is not higher than ${inTheWay}, so nobody would be offered it`)
}

function replaceOnce(text, pattern, version, name) {
  if (!pattern.test(text)) throw new Error(`${name} has no version to replace`)
  return text.replace(pattern, (_, before, after) => `${before}${version}${after}`)
}

/** Writes the version into the app's files, and a section with the waiting changes into CHANGELOG.md. */
export function writeVersion(root, version, date) {
  const change = (name, edit) => {
    const file = join(root, name)
    writeFileSync(file, edit(readFileSync(file, 'utf8').replaceAll('\r\n', '\n'), name))
  }
  const json = (edit) => (text) => {
    const content = JSON.parse(text)
    edit(content)
    return `${JSON.stringify(content, null, 2)}\n`
  }
  change('ui/package.json', json((content) => (content.version = version)))
  change('ui/package-lock.json', json((content) => (content.version = content.packages[''].version = version)))
  change('ui/src-tauri/tauri.conf.json', json((content) => (content.version = version)))
  change('ui/src-tauri/Cargo.toml', (text, name) => replaceOnce(text, /^(version = ")[^"]+(")$/m, version, name))
  change('ui/src-tauri/Cargo.lock', (text, name) =>
    replaceOnce(text, /^(name = "meetingnotes-shell"\nversion = ")[^"]+(")$/m, version, name),
  )
  change('CHANGELOG.md', (text) => release(text, readEntries(join(root, 'changelog.d')), version, date))
}

function main([version, ...existing]) {
  if (!version) throw new Error('Use: test-version.mjs <version> [versions that exist already...]')
  checkVersion(version, existing)
  writeVersion(fileURLToPath(new URL('..', import.meta.url)), version, today())
  console.log(`The files to build have ${version}`)
}

if (process.argv[1] && realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url))) {
  try {
    main(process.argv.slice(2))
  } catch (error) {
    console.error(error.message)
    process.exit(1)
  }
}

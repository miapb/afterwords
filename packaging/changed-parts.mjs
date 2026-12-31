// Which parts of the app a pull request can change, so that the checks of the others are left out (ci.yml):
//   git diff --name-only --no-renames HEAD^1 HEAD | node packaging/changed-parts.mjs >> "$GITHUB_OUTPUT"
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

/**
 * What none of the checks that can be left out read. Not here, so that they count for all: ci.yml, .github/actions/
 * and this script.
 */
const NOWHERE =
  /^(changelog\.d|docs|packaging(?!\/changed-parts\.)|phase0|\.claude|\.github\/ISSUE_TEMPLATE)\/|^\.github\/workflows\/(?!ci\.yml$)|^(CLAUDE|CODE_OF_CONDUCT|CONTRIBUTING|PRIVACY|README|SECURITY|THIRD_PARTY)\.md$/

/**
 * For each part, the files that can't change what its checks find. The list is of these, and not of the files that
 * matter, so that a place nobody thought of is checked by all.
 */
const ELSEWHERE = {
  service: /^(ui|e2e|site)\/|^(CHANGELOG|GUIDE)\.md$/,
  // The interface takes its types from the service's openapi.json and the headings it knows from its
  // section-names.json, and the download page its guide from GUIDE.md.
  ui: /^(service\/(?!(?:openapi|section-names)\.json$)|quality\/|e2e\/)/,
  // A test of the shell reads ui/src/lib/services.ts.
  shell: /^(service|quality|e2e|site)\/|^(CHANGELOG|GUIDE)\.md$/,
  // The app shows CHANGELOG.md.
  app: /^(quality|site|ui\/src-tauri)\/|^GUIDE\.md$/,
}

export function changedParts(files) {
  return Object.fromEntries(
    Object.entries(ELSEWHERE).map(([part, elsewhere]) => [
      part,
      files.length === 0 || files.some((file) => !NOWHERE.test(file) && !elsewhere.test(file)),
    ]),
  )
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const files = readFileSync(0, 'utf8').split('\n').filter(Boolean)
  for (const [part, changed] of Object.entries(changedParts(files))) console.log(`${part}=${changed}`)
}

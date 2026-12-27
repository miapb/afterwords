// Whether a commit is ready for a release, from the jobs of the workflow Release check and the numbers its recordings
// kept (e2e/tests/recordings/record.ts). Writes the table on the run's page, and fails when a part is not green:
//   node packaging/release-check.mjs jobs.json numbers
import { appendFileSync, existsSync, readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'

/** The names of the parts in release-check.yml. A part that did not run is not green either. */
export const PARTS = ['Installed Windows app', 'Test recordings', 'Linux app', 'Test summaries']
const LANGUAGES = { no: 'Norwegian', en: 'English', sv: 'Swedish', da: 'Danish', de: 'German', fr: 'French', nl: 'Dutch' }

/** What is not green, with a link to each. No job is skipped in a good run. `jobs` is GitHub's list of the jobs of the run. */
export function judge(jobs) {
  return PARTS.map((part) => {
    const own = jobs.filter(({ name }) => name.startsWith(`${part} / `))
    const red = own.filter(({ conclusion }) => conclusion !== 'success')
    return { part, green: own.length - red.length, red }
  })
}

/** The languages whose call kept no numbers, so that a call that nobody starts any more is noticed. */
export const silent = (numbers) => Object.keys(LANGUAGES).filter((language) => !numbers[`phone-${language}`])

export const isReady = (parts, recordings, windows) =>
  parts.every(({ green, red }) => green > 0 && red.length === 0) && [recordings, windows].every((numbers) => silent(numbers).length === 0)

const table = (rows) => rows.map((cells, n) => `| ${cells.join(' | ')} |\n${n === 0 ? `|${' --- |'.repeat(cells.length)}\n` : ''}`).join('')
const percent = (share) => `${Math.round(share * 100)} %`

/** The call that is the same in every language, side by side. `numbers` has what each test kept, by its name. */
export function calls(recordings, windows) {
  const row = (what, numbers, show) => [
    what,
    ...Object.keys(LANGUAGES).map((language) => {
      const kept = numbers[`phone-${language}`]
      return (kept && show(kept)) ?? '**no answer**'
    }),
  ]
  const instead = (got, right) => (got === right ? String(got) : `**${got}** and not ${right}`)
  const lost = ({ lost: { mic, system } }) => `${percent(mic)}, ${percent(system)}`
  return table([
    ['The same call in', ...Object.values(LANGUAGES)],
    row('Language of the transcript', recordings, ({ language }) => instead(language.written, language.spoken)),
    row('People', recordings, ({ people }) => instead(people.heard, people.there)),
    row('Words lost: microphone, computer', recordings, lost),
    row('Title', recordings, ({ summary }) => summary?.title.replaceAll('|', ' ')),
    row('Decisions', recordings, ({ summary }) => summary?.decisions),
    row('Action items', recordings, ({ summary }) => summary?.tasks),
    row('With the right person', recordings, ({ summary }) => summary?.owners),
    row('Installed on Windows: people', windows, ({ people }) => instead(people.heard, people.there)),
    row('Installed on Windows: words lost', windows, lost),
  ])
}

export function page(parts, recordings, windows) {
  const links = (red) => red.map(({ name, html_url }) => `[${name.split(' / ').slice(1).join(' / ')}](${html_url})`).join(', ')
  return [
    `# ${isReady(parts, recordings, windows) ? 'Ready for a release' : 'Not ready for a release'}\n`,
    table([
      ['Part', 'Green', 'Not green'],
      ...parts.map(({ part, green, red }) => [part, green, links(red) || (green ? '' : '**did not run**')]),
    ]),
    calls(recordings, windows),
    'The jobs have more numbers on this page. Test summaries only counts how good the summaries are, and that turns nothing red.\n',
  ].join('\n')
}

/** What the tests of one workflow kept: a folder for each of its jobs, with a file for each test. */
export function read(folder, workflow) {
  if (!existsSync(folder)) return {}
  const jobs = readdirSync(folder).filter((name) => name.startsWith(`numbers-${workflow}-`))
  const files = jobs.flatMap((job) => readdirSync(join(folder, job)).map((file) => [file.replace(/\.json$/, ''), join(folder, job, file)]))
  return Object.fromEntries(files.map(([name, file]) => [name, JSON.parse(readFileSync(file, 'utf8'))]))
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? '').href) {
  const [jobs, folder] = process.argv.slice(2)
  if (!jobs || !folder) throw new Error('Use: release-check.mjs <jobs.json> <folder with the numbers>')
  const { jobs: listed, total_count: all } = JSON.parse(readFileSync(jobs, 'utf8'))
  if (listed.length < all) throw new Error(`Only ${listed.length} of the ${all} jobs are in ${jobs}`)
  const parts = judge(listed)
  const [recordings, windows] = ['recordings', 'windows'].map((workflow) => read(folder, workflow))
  const text = page(parts, recordings, windows)
  console.log(text)
  if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, text)
  if (!isReady(parts, recordings, windows)) {
    const names = parts.flatMap(({ part, green, red }) => (red.length ? red.map(({ name }) => name) : green ? [] : [`${part} (did not run)`]))
    const calls = [...silent(recordings), ...silent(windows).map((language) => `${language} on Windows`)]
    if (calls.length) names.push(`no numbers of the call in ${calls.join(', ')}`)
    console.log(`::error::Not ready for a release: ${names.join(', ')}`)
    process.exitCode = 1
  }
}

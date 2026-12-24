import changelog from '../../../CHANGELOG.md?raw'
import { parseDayKey } from './dates'

export interface Release {
  version: string
  /** Null when the changelog has no date for it. */
  date: Date | null
  /** Markdown, with the kinds of change as headings one level below the version. */
  notes: string
}

/** The released versions in a changelog, newest first. What is still under Unreleased is left out. */
export function readReleases(text: string): Release[] {
  const [released = ''] = text.replaceAll('\r\n', '\n').split(/^\[.+\]: /m)
  return released
    .split(/^## /m)
    .slice(1)
    .flatMap((section) => {
      const [, version, day] = /^\[(\d+\.\d+\.\d+)\](?: - (\S+))?/.exec(section) ?? []
      if (!version) return []
      const notes = section.slice(section.indexOf('\n') + 1).replace(/^### /gm, '#### ').trim()
      return [{ version, date: day ? parseDayKey(day) : null, notes }]
    })
}

/** Every release up to this version of the app. It comes with the app, so nothing is fetched. */
export const RELEASES = readReleases(changelog)

function isNewer(version: string, than: string): boolean {
  const [a, b] = [version.split('.').map(Number), than.split('.').map(Number)]
  const at = a.findIndex((n, i) => n !== b[i])
  return (a[at] ?? 0) > (b[at] ?? 0)
}

/** What came after the version last `seen`; only the newest when that is not known. */
export function releasesSince(releases: readonly Release[], seen: string | null): Release[] {
  return seen === null ? releases.slice(0, 1) : releases.filter((r) => isNewer(r.version, seen))
}

/** The version whose notes were last read on this PC; the tests of the installed app use this name too. */
export const NOTES_SEEN_KEY = 'meetingnotes.notesSeen'

export function readNotesSeen(): string | null {
  try {
    const stored = window.localStorage.getItem(NOTES_SEEN_KEY)
    return stored && /^\d+\.\d+\.\d+$/.test(stored) ? stored : null
  } catch {
    return null
  }
}

export function storeNotesSeen(version: string) {
  try {
    window.localStorage.setItem(NOTES_SEEN_KEY, version)
  } catch {
    // The notes then show again at the next start.
  }
}

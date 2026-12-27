import { version } from '../../package.json'
import { isTestVersion, NOTES_SEEN_KEY, readNotesSeen, readReleases, RELEASES, releasesSince, versionName } from './releaseNotes'

const CHANGELOG = `# Changelog

What changed.

## [Unreleased]

### Added

- Not out yet.

## [0.10.0] - 2027-01-15

### Added

- Cake at
  every meeting.

### Fixed

- Crumbs.

## [0.9.0] - 2027-01-02

### Fixed

- Tea.

## [0.1.0]

First version.

[Unreleased]: https://example.org/compare/v0.10.0...HEAD
[0.10.0]: https://example.org/compare/v0.9.0...v0.10.0
`

describe('readReleases', () => {
  it('gives the released versions with their dates and notes', () => {
    expect(readReleases(CHANGELOG)).toEqual([
      { version: '0.10.0', date: new Date(2027, 0, 15), notes: '#### Added\n\n- Cake at\n  every meeting.\n\n#### Fixed\n\n- Crumbs.' },
      { version: '0.9.0', date: new Date(2027, 0, 2), notes: '#### Fixed\n\n- Tea.' },
      { version: '0.1.0', date: null, notes: 'First version.' },
    ])
  })

  it('reads a changelog with Windows line ends the same way', () => {
    expect(readReleases(CHANGELOG.replaceAll('\n', '\r\n'))).toEqual(readReleases(CHANGELOG))
  })

  it('has notes for the version of this app, and they are the newest', () => {
    expect(RELEASES[0]?.version).toBe(version)
    expect(RELEASES.every((r) => r.notes.length > 0)).toBe(true)
  })
})

describe('releasesSince', () => {
  const since = (seen: string | null) => releasesSince(readReleases(CHANGELOG), seen).map((r) => r.version)

  it('gives every version after the one last seen', () => {
    expect(since('0.1.0')).toEqual(['0.10.0', '0.9.0'])
    expect(since('0.9.0')).toEqual(['0.10.0'])
  })

  it('gives nothing for the newest version, or after going back to an older one', () => {
    expect(since('0.10.0')).toEqual([])
    expect(since('1.0.0')).toEqual([])
  })

  it('gives only the newest when it is not known what was seen', () => {
    expect(since(null)).toEqual(['0.10.0'])
  })
})

describe('test versions', () => {
  const section = (version: string) => `## [${version}] - 2027-01-15\n\n### Added\n\n- ${version}.\n\n`
  const since = (seen: string, ...versions: string[]) =>
    releasesSince(readReleases(`# Changelog\n\n${versions.map(section).join('')}`), seen).map((r) => r.version)

  it('are told apart by their number', () => {
    expect(isTestVersion('0.5.0-beta.1')).toBe(true)
    expect(isTestVersion('0.5.0')).toBe(false)
    expect(versionName('0.5.0-beta.1')).toBe('Test version 0.5.0-beta.1')
    expect(versionName('0.5.0')).toBe('AfterWords 0.5.0')
  })

  it('come after the release before them, in order, and before their own release', () => {
    expect(since('0.4.0', '0.5.0-beta.1', '0.4.0')).toEqual(['0.5.0-beta.1'])
    expect(since('0.5.0-beta.9', '0.5.0-beta.10', '0.4.0')).toEqual(['0.5.0-beta.10'])
    expect(since('0.5.0-beta.10', '0.5.0-beta.10', '0.4.0')).toEqual([])
    expect(since('0.5.0-beta.10', '0.5.0', '0.4.0')).toEqual(['0.5.0'])
    expect(since('0.5.0', '0.5.0-beta.10', '0.4.0')).toEqual([])
  })

  it('are remembered as the version whose notes were read', () => {
    localStorage.setItem(NOTES_SEEN_KEY, '0.5.0-beta.1')
    expect(readNotesSeen()).toBe('0.5.0-beta.1')
    localStorage.setItem(NOTES_SEEN_KEY, '0.5.0-beta')
    expect(readNotesSeen()).toBeNull()
    localStorage.clear()
  })
})

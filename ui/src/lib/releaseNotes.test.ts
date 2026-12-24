import { version } from '../../package.json'
import { readReleases, RELEASES, releasesSince } from './releaseNotes'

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

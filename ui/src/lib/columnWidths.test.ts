import { describe, expect, it } from 'vitest'
import { COLUMN_DEFAULTS, COLUMN_MAX, COLUMN_MIN, COLUMN_WIDTHS_KEY, readColumnWidths, widthForNames, writeColumnWidths } from './columnWidths'

const storage = (value: string | null) => ({ getItem: (key: string) => (key === COLUMN_WIDTHS_KEY ? value : null) })

describe('the action item column widths', () => {
  it('are the usual ones when nothing or nonsense is stored', () => {
    expect(readColumnWidths(undefined)).toEqual(COLUMN_DEFAULTS)
    expect(readColumnWidths(storage(null))).toEqual(COLUMN_DEFAULTS)
    expect(readColumnWidths(storage('{not json'))).toEqual(COLUMN_DEFAULTS)
    expect(readColumnWidths(storage('{"owner":"wide","due":null}'))).toEqual(COLUMN_DEFAULTS)
  })

  it('keep what was stored, within the limits', () => {
    const read = readColumnWidths(storage('{"owner":200.4,"due":5,"meeting":9000}'))
    expect(read).toEqual({ owner: 200, due: COLUMN_MIN, meeting: COLUMN_MAX })
  })

  it('are written as they are read', () => {
    let kept = ''
    writeColumnWidths({ setItem: (_key, value) => (kept = value) }, { owner: 150, due: 104, meeting: 300 })
    expect(readColumnWidths(storage(kept))).toEqual({ owner: 150, due: 104, meeting: 300 })
  })

  it('have room for the longest name', () => {
    // As measured in the app: the field, its padding and the letters of the widest one.
    expect(widthForNames(['me', 'Aleksander Christoffersen-Haugland'])).toBeGreaterThanOrEqual(259)
    expect(widthForNames([])).toBeLessThan(COLUMN_DEFAULTS.owner)
  })
})

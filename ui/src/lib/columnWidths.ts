export type Column = 'owner' | 'due' | 'meeting'
export type ColumnWidths = Record<Column, number>

export const COLUMN_WIDTHS_KEY = 'meetingnotes.actionItemColumns'
export const COLUMN_DEFAULTS: ColumnWidths = { owner: 116, due: 120, meeting: 170 }
export const COLUMN_MIN = 80
export const COLUMN_MAX = 420
const COLUMNS: readonly Column[] = ['owner', 'due', 'meeting']

const clampColumn = (width: number) => Math.round(Math.min(Math.max(width, COLUMN_MIN), COLUMN_MAX))

// The names are 14 px; this is a little more than their letters take on average, so that wide ones fit too.
const LETTER = 7.6
const FIELD_PADDING = 22

/** The width a field needs to show the longest of these names in full, in px and about. */
export const widthForNames = (names: readonly string[]) =>
  Math.ceil(Math.max(0, ...names.map((name) => name.length)) * LETTER) + FIELD_PADDING

export function readColumnWidths(storage: Pick<Storage, 'getItem'> | undefined): ColumnWidths {
  let parsed: unknown
  try {
    parsed = JSON.parse(storage?.getItem(COLUMN_WIDTHS_KEY) ?? 'null')
  } catch {
    return COLUMN_DEFAULTS
  }
  if (typeof parsed !== 'object' || parsed === null) return COLUMN_DEFAULTS
  const widths = { ...COLUMN_DEFAULTS }
  for (const column of COLUMNS) {
    const value: unknown = (parsed as Record<string, unknown>)[column]
    if (typeof value === 'number' && Number.isFinite(value)) widths[column] = clampColumn(value)
  }
  return widths
}

export function writeColumnWidths(storage: Pick<Storage, 'setItem'> | undefined, widths: ColumnWidths) {
  try {
    storage?.setItem(COLUMN_WIDTHS_KEY, JSON.stringify(widths))
  } catch {
    // Storage full or blocked: the widths last until the app closes.
  }
}

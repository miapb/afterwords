import { useState, type CSSProperties, type RefObject } from 'react'
import { ResizeHandle } from '../../components/ResizeHandle'
import { COLUMN_DEFAULTS, COLUMN_MAX, COLUMN_MIN, readColumnWidths, widthForNames, writeColumnWidths, type Column } from '../../lib/columnWidths'
import styles from './ActionItems.module.css'

/**
 * Column widths shared by the action items page and a meeting's block, kept between visits; sized holds the columns.
 * With `owners`, the owner column is wide enough for them until the person chooses a width.
 */
export function useColumnSizing(sized: RefObject<HTMLElement | null>, owners: readonly string[] = []) {
  const [stored, setWidths] = useState(() => readColumnWidths(window.localStorage))
  const forOwners = Math.min(Math.max(widthForNames(owners), COLUMN_DEFAULTS.owner), COLUMN_MAX)
  const chosen = stored.owner !== COLUMN_DEFAULTS.owner
  const widths = chosen ? stored : { ...stored, owner: forOwners }
  const style = {
    // Never so wide that the tasks have no room; a chosen width is left alone.
    '--col-owner': chosen ? `${widths.owner}px` : `min(${widths.owner}px, 45cqi)`,
    '--owner-names': `${forOwners}px`,
    '--col-due': `${widths.due}px`,
    '--col-meeting': `${widths.meeting}px`,
  }
  const handle = (column: Column, name: string) => (
    <ResizeHandle
      label={`Width of the ${name} column`}
      growsTo="left"
      value={widths[column]}
      min={COLUMN_MIN}
      max={COLUMN_MAX}
      initial={COLUMN_DEFAULTS[column]}
      className={styles.columnHandle}
      onPreview={(width) =>
        // Back where it was, with its limit, when nothing moved.
        sized.current?.style.setProperty(`--col-${column}`, width === widths[column] ? style[`--col-${column}`] : `${width}px`)
      }
      onCommit={(width) => {
        const next = { ...stored, [column]: width }
        setWidths(next)
        writeColumnWidths(window.localStorage, next)
      }}
    />
  )
  return { style: style as CSSProperties, handle }
}

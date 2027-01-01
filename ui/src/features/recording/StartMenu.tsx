import { useState, type RefObject } from 'react'
import { useMeetingTypes, useMeetings, useSeries } from '../../api/queries'
import type { RecordAs } from '../../api/types'
import { Icon } from '../../components/Icon'
import { Menu, type MenuItem } from '../../components/Menu'
import { isPhone } from '../../lib/system'

const OTHER_WAYS = 'Other ways'
/** How many series the menu shows before it is asked for all. */
const LATEST = 3

interface Props {
  buttonClassName: string
  wordsClassName: string | undefined
  /** Around the button and its menu. */
  className?: string
  triggerRef: RefObject<HTMLButtonElement | null>
  alignEnd: boolean
  /** No button beside it starts a recording, so this one says in words what it has. */
  alone: boolean
  /** A recording can be started. */
  records: boolean
  starting: boolean
  comparing: boolean
  onStart: (how: RecordAs) => void
  onOpen: () => void
  onNotes: () => void
  onImport: () => void
  onCompare: () => void
}

/** The other ways to start: in a series, which brings its type, as one type of meeting, or without recording. */
export function StartMenu({ buttonClassName, wordsClassName, className, triggerRef, alignEnd, alone, records, starting, comparing, onStart, onOpen, onNotes, onImport, onCompare }: Props) {
  const types = useMeetingTypes().data ?? []
  const series = useSeries().data ?? []
  const [opened, setOpened] = useState(false)
  const [all, setAll] = useState(false)
  // One more than the limit costs the same line as the button that would hide it.
  const few = series.length <= LATEST + 1
  const { data: meetings, isError } = useMeetings({ archived: 'include' }, records && opened && !few)
  // The general type goes without saying.
  const typeLabel = (id: number | null) => types.slice(1).find((t) => t.id === id)?.label
  const lastMet = (id: number) => meetings?.find((m) => m.series_id === id)?.started_at ?? ''
  const latest = () => [...series].sort((a, b) => lastMet(b.id).localeCompare(lastMet(a.id))).slice(0, LATEST)
  // None before the meetings are there: a series that changes places under the pointer could record in the wrong one.
  const listed = few || all || isError ? series : meetings ? latest() : []
  const recordings: MenuItem[] = [
    ...listed.map((s) => ({
      key: `series-${String(s.id)}`,
      label: s.name,
      hint: typeLabel(s.type_id),
      group: 'Record the next meeting in',
      disabled: starting,
      onSelect: () => onStart({ series_id: s.id }),
    })),
    ...(listed.length < series.length
      ? [{ key: 'all-series', label: `All ${String(series.length)} series…`, group: 'Record the next meeting in', staysOpen: true, onSelect: () => setAll(true) }]
      : []),
    ...types.map((t) => ({
      key: `type-${String(t.id)}`,
      label: t.label,
      group: 'Record as',
      disabled: starting,
      onSelect: () => onStart({ type_id: t.id }),
    })),
  ]
  const group = alone && !records ? undefined : OTHER_WAYS
  const others: MenuItem[] = [
    { key: 'notes', label: 'Notes without a recording', group, onSelect: onNotes },
    // A phone has no folders to choose the file from; its own way to do that comes later.
    ...(isPhone() ? [] : [{ key: 'import', label: 'From an audio file', group, onSelect: onImport }]),
    { key: 'compare', label: 'Compare notes', group, disabled: comparing, onSelect: onCompare },
  ]
  return (
    <Menu
      label="Ways to start a meeting"
      buttonLabel={alone ? undefined : 'More ways to start'}
      className={className}
      buttonClassName={buttonClassName}
      triggerRef={triggerRef}
      button={
        alone ? (
          <>
            <Icon name="plus" size={16} />
            <span className={wordsClassName}>{records ? 'More ways to start' : isPhone() ? 'Add notes' : 'Add notes or a file'}</span>
          </>
        ) : (
          <Icon name="chevron" size={12} />
        )
      }
      align={alignEnd ? 'end' : 'start'}
      items={records ? [...recordings, ...others] : others}
      onOpen={() => {
        setOpened(true)
        setAll(false)
        onOpen()
      }}
    />
  )
}

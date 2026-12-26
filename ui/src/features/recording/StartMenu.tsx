import type { RefObject } from 'react'
import { useMeetingTypes, useSeries } from '../../api/queries'
import type { RecordAs } from '../../api/types'
import { Icon } from '../../components/Icon'
import { Menu, type MenuItem } from '../../components/Menu'

const OTHER_WAYS = 'Other ways'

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
  const typeLabel = (id: number | null) => (types.find((t) => t.id === id) ?? types[0])?.label
  const recordings: MenuItem[] = [
    ...series.map((s) => ({
      key: `series-${String(s.id)}`,
      label: s.name,
      hint: typeLabel(s.type_id),
      group: 'Record the next meeting in',
      disabled: starting,
      onSelect: () => onStart({ series_id: s.id }),
    })),
    ...types.map((t) => ({
      key: `type-${String(t.id)}`,
      label: t.label,
      group: 'Record as',
      disabled: starting,
      onSelect: () => onStart({ type_id: t.id }),
    })),
  ]
  const group = alone ? undefined : OTHER_WAYS
  const others: MenuItem[] = [
    { key: 'notes', label: 'Notes without a recording', group, onSelect: onNotes },
    { key: 'import', label: 'From an audio file', group, onSelect: onImport },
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
            <span className={wordsClassName}>Add notes or a file</span>
          </>
        ) : (
          <Icon name="chevron" size={12} />
        )
      }
      align={alignEnd ? 'end' : 'start'}
      items={records ? [...recordings, ...others] : others}
      onOpen={onOpen}
    />
  )
}

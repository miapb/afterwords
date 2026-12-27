import { useMeetingTypes, useSeries } from '../../api/queries'
import type { RecordAs } from '../../api/types'
import { Icon } from '../../components/Icon'
import { Menu, type MenuItem } from '../../components/Menu'

interface Props {
  buttonClassName: string
  /** Around the button and its menu. */
  className?: string
  alignEnd: boolean
  disabled: boolean
  onStart: (how: RecordAs) => void
}

/** Starts a recording in a series, which brings its type, or as one type of meeting. */
export function RecordAsMenu({ buttonClassName, className, alignEnd, disabled, onStart }: Props) {
  const types = useMeetingTypes().data ?? []
  const series = useSeries().data ?? []
  const typeLabel = (id: number | null) => (types.find((t) => t.id === id) ?? types[0])?.label
  const items: MenuItem[] = [
    ...series.map((s) => ({
      key: `series-${String(s.id)}`,
      label: s.name,
      hint: typeLabel(s.type_id),
      group: 'Record the next meeting in',
      disabled,
      onSelect: () => onStart({ series_id: s.id }),
    })),
    ...types.map((t) => ({
      key: `type-${String(t.id)}`,
      label: t.label,
      group: 'Record as',
      disabled,
      onSelect: () => onStart({ type_id: t.id }),
    })),
  ]
  if (items.length === 0) return null
  return (
    <Menu
      label="Record as"
      buttonLabel="Choose a type or series to record"
      className={className}
      buttonClassName={buttonClassName}
      button={<Icon name="chevron" size={12} />}
      align={alignEnd ? 'end' : 'start'}
      items={items}
    />
  )
}

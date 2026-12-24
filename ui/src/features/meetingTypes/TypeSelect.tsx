import { useMeetingTypes } from '../../api/queries'
import controls from '../../styles/controls.module.css'

interface Props {
  id?: string
  /** Null is the general type. */
  value: number | null
  onChange: (typeId: number) => void
  ariaLabel?: string
  describedBy?: string
  disabled?: boolean
}

/** The meeting types as a drop-down, for forms. */
export function TypeSelect({ id, value, onChange, ariaLabel, describedBy, disabled }: Props) {
  const types = useMeetingTypes().data ?? []
  return (
    <select
      id={id}
      className={controls.select}
      aria-label={ariaLabel}
      aria-describedby={describedBy}
      value={value ?? types[0]?.id ?? ''}
      disabled={disabled ?? types.length === 0}
      onChange={(e) => onChange(Number(e.target.value))}
    >
      {types.map((t) => (
        <option key={t.id} value={t.id}>
          {t.label}
        </option>
      ))}
    </select>
  )
}

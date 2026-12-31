import { useEngines } from '../api/queries'
import type { EngineName } from '../api/types'
import { choosable, ENGINE_ORDER, engineName, findEngine } from '../lib/engines'
import controls from '../styles/controls.module.css'

interface Props {
  id?: string
  value: EngineName
  onChange: (engine: EngineName) => void
  disabled?: boolean
  describedBy?: string
  ariaLabel?: string
}

/** Engine picker; an engine that cannot run now says so in its option. */
export function EngineSelect({ id, value, onChange, disabled, describedBy, ariaLabel }: Props) {
  const engines = useEngines()
  return (
    <select
      id={id}
      className={controls.select}
      value={value}
      disabled={disabled}
      aria-describedby={describedBy}
      aria-label={ariaLabel}
      onChange={(e) => onChange(ENGINE_ORDER.find((name) => name === e.target.value) ?? value)}
    >
      {choosable(engines.data, value).map((name) => {
        const status = findEngine(engines.data, name)
        return (
          <option key={name} value={name}>
            {engineName(name, status)}
            {status && !status.usable ? ' (not ready)' : ''}
          </option>
        )
      })}
    </select>
  )
}

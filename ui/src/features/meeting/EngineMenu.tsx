import { use } from 'react'
import { useEngines } from '../../api/queries'
import type { EngineName } from '../../api/types'
import { ENGINES_SECTION_ID, OpenSettingsContext } from '../../app/openSettings'
import { Menu, type MenuItem } from '../../components/Menu'
import { choosable, engineName, findEngine, WHERE_UNCHECKED, whereText, whereUnchecked } from '../../lib/engines'
import styles from './MeetingTopBar.module.css'
import { TriggerText } from './TriggerText'

interface Props {
  value: EngineName
  onChange: (engine: EngineName) => void
  /** Name of the choice, such as "Summary engine". */
  label: string
}

/** The summary engine as a small menu; an engine that cannot run says what is missing. */
export function EngineMenu({ value, onChange, label }: Props) {
  const engines = useEngines()
  const openSettings = use(OpenSettingsContext)
  const current = engineName(value, findEngine(engines.data, value))
  const items: MenuItem[] = choosable(engines.data, value).map((name) => {
    const status = findEngine(engines.data, name)
    const unusable = status != null && !status.usable
    return {
      key: name,
      label: engineName(name, status),
      checked: name === value,
      disabled: unusable && name !== value,
      hint: status ? (unusable ? status.reason ?? 'Not ready' : whereText(status)) : whereUnchecked(engines) ? WHERE_UNCHECKED : undefined,
      onSelect: () => onChange(name),
    }
  })
  if (engines.data?.some((s) => !s.usable && s.included !== false)) {
    items.push({ key: 'set-up', label: 'Set up engines in Settings', onSelect: () => openSettings(ENGINES_SECTION_ID) })
  }
  return (
    <Menu
      label={label}
      button={<TriggerText text={current} />}
      buttonLabel={`${label}: ${current}`}
      buttonClassName={styles.ghost}
      items={items}
    />
  )
}

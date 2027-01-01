import { cx } from '../../lib/cx'
import styles from './SettingsNav.module.css'
import { SETTINGS_GROUPS } from './settingsSections'

interface Props {
  current: string
  /** Sections the page leaves out. */
  absent: readonly string[]
  onOpen: (id: string) => void
}

/** The settings' own menu: one section is shown at a time. */
export function SettingsNav({ current, absent, onOpen }: Props) {
  return (
    <nav className={styles.nav} aria-label="Settings sections">
      {SETTINGS_GROUPS.filter((group) => group.items.some((item) => !absent.includes(item.id))).map((group, index) => (
        <div key={group.title} className={styles.navGroup} role="group" aria-labelledby={`settings-menu-${index}`}>
          <p id={`settings-menu-${index}`} className={styles.navTitle}>
            {group.title}
          </p>
          {group.items
            .filter((item) => !absent.includes(item.id))
            .map((item) => (
              <button
                key={item.id}
                type="button"
                className={cx(styles.navItem, current === item.id && styles.navItemOn, 'press')}
                aria-current={current === item.id ? 'page' : undefined}
                onClick={() => onOpen(item.id)}
              >
                {item.label}
              </button>
            ))}
        </div>
      ))}
    </nav>
  )
}

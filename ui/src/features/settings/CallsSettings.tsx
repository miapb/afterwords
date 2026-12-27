import { useRef } from 'react'
import { Checkbox } from '../../components/Checkbox'
import { Icon } from '../../components/Icon'
import styles from './CallsSettings.module.css'
import type { Draft } from './SettingsSection'

/** Noticing calls, and the programs it leaves alone, which "Never ask for" in the question fills. */
export function CallsSettings({ draft }: { draft: Draft }) {
  const list = useRef<HTMLDivElement>(null)
  const programs = draft.get('calls_left_alone')
  return (
    <div className={styles.calls} ref={list}>
      <Checkbox
        label="Ask when a call starts or ends"
        hint="AfterWords looks at which program uses the microphone, such as Teams or Zoom. It hears nothing until you record, and never starts or stops a recording because of a call without asking."
        checked={draft.get('notice_calls')}
        onChange={(v) => draft.choose('notice_calls', v)}
      />
      {programs.length > 0 && (
        <div className={styles.programs}>
          <p id="calls-left-alone" className={styles.label}>
            Never ask for
          </p>
          <ul className={styles.list} aria-labelledby="calls-left-alone">
            {programs.map((program) => (
              <li key={program} className={styles.program}>
                <span className={styles.name}>{program}</span>
                <button
                  type="button"
                  className={styles.remove}
                  aria-label={`Ask for ${program} again`}
                  title="Ask again"
                  onClick={() => {
                    // The button goes with its program, and the focus must not go with it.
                    list.current?.querySelector('input')?.focus()
                    draft.choose('calls_left_alone', programs.filter((p) => p !== program))
                  }}
                >
                  <Icon name="close" size={12} />
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

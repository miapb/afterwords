import { useSpeakersStatus } from '../../api/queries'
import type { Settings } from '../../api/types'
import { Advanced } from '../../components/Advanced'
import { Checkbox } from '../../components/Checkbox'
import { ErrorState, Loading } from '../../components/States'
import { cx } from '../../lib/cx'
import { NumberField } from './fields'
import styles from './SettingsPage.module.css'
import { SettingsSection } from './SettingsSection'

export function SpeakersSettings({ settings }: { settings: Settings }) {
  return (
    <SettingsSection
      id="speakers"
      title="Speaker labels"
      settings={settings}
      keys={['label_speakers_default', 'speaker_labels_max_minutes']}
      description="Splits the call and your microphone by voice, so people on a call or in the same room become Speaker 1, Speaker 2. Done on this PC."
    >
      {(d) => (
        <div className={styles.grid}>
          <div className={styles.wide}>
            <SpeakersStatusPanel />
          </div>
          <div className={styles.wide}>
            <Checkbox
              label="Label speakers in new meetings"
              hint="On from the start. It takes a little longer, and each meeting can still turn it on or off."
              checked={d.get('label_speakers_default')}
              onChange={(v) => d.choose('label_speakers_default', v)}
            />
          </div>
          <Advanced>
            <NumberField
              label="Longest audio to label (minutes)"
              hint="Longer meetings get no labels."
              value={d.get('speaker_labels_max_minutes')}
              onChange={(v) => d.set('speaker_labels_max_minutes', v)}
              onBlur={d.commit}
              onInvalid={() => d.discard('speaker_labels_max_minutes')}
              min={1}
              max={600}
            />
          </Advanced>
        </div>
      )}
    </SettingsSection>
  )
}

function SpeakersStatusPanel() {
  const status = useSpeakersStatus()
  if (status.isPending) return <Loading label="Checking speaker labels" />
  if (status.isError) return <ErrorState title="Speaker label status unknown" error={status.error} />
  const s = status.data
  return (
    <div className={styles.engines}>
      <div className={styles.engine}>
        <span className={cx(styles.dot, s.usable ? styles.ready : styles.notReady)} aria-hidden="true" />
        <div>
          <p className={styles.engineName}>
            Built in<span className={styles.engineModel}>{s.model}</span>
          </p>
          <p className={styles.engineText}>
            {s.usable ? 'Ready.' : 'Not ready.'} {s.reason ?? s.note ?? ''}
          </p>
        </div>
      </div>
    </div>
  )
}

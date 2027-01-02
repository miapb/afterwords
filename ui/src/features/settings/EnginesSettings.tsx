import { useState } from 'react'
import { useEngines, useSummaryModel, useUpdateSettings } from '../../api/queries'
import { errorText } from '../../api/errors'
import type { EngineName, EngineStatus, Settings } from '../../api/types'
import { ENGINES_SECTION_ID } from '../../app/openSettings'
import { Button } from '../../components/Button'
import { Icon } from '../../components/Icon'
import { ErrorState, Loading } from '../../components/States'
import { choiceName, ENGINE_ORDER, findEngine, setupOrder } from '../../lib/engines'
import { soundTo } from '../../lib/speechService'
import { EngineLines, EngineSetup } from '../engines/EngineSetup'
import engineStyles from '../engines/Engines.module.css'
import { SelectField } from './fields'
import styles from './SettingsPage.module.css'

/** Pick an engine, then set that one up; first in Settings, since nothing gets summarized without one. */
export function EnginesSettings({ settings }: { settings: Settings }) {
  const engines = useEngines()
  const service = soundTo(settings)
  const title = `${ENGINES_SECTION_ID}-title`
  const [picked, setPicked] = useState<EngineName | null>(null)
  const shown = findEngine(engines.data, picked ?? settings.default_engine) ?? engines.data?.[0]
  return (
    <section id={ENGINES_SECTION_ID} className={styles.section} aria-labelledby={title}>
      <div className={styles.sectionHead}>
        <h2 id={title} className={styles.sectionTitle} tabIndex={-1}>
          Engines
        </h2>
      </div>
      <p className={styles.sectionText}>
        {service ? `Recordings are turned into text by ${service.name}.` : 'Recordings are transcribed on this PC.'} The engine writes the summary from the transcript and your notes.
      </p>
      {engines.isPending && <Loading label="Checking the engines" />}
      {engines.isError && (
        <ErrorState title="The engines could not be loaded" error={engines.error} onRetry={() => void engines.refetch()} />
      )}
      {engines.data && shown && (
        <>
          <SelectField
            label="Engine"
            value={shown.name}
            onChange={(value) => setPicked(ENGINE_ORDER.find((name) => name === value) ?? null)}
            options={setupOrder(engines.data).flatMap((name) => {
              const status = findEngine(engines.data, name)
              if (!status) return []
              const mark = settings.default_engine === name && !status.needs_choice ? ' (default)' : status.usable ? '' : ' (not set up)'
              return [{ value: name, label: `${choiceName(name, status)}${mark}` }]
            })}
          />
          <EngineCard key={shown.name} status={shown} isDefault={settings.default_engine === shown.name && !shown.needs_choice} />
        </>
      )}
    </section>
  )
}

function EngineCard({ status, isDefault }: { status: EngineStatus; isDefault: boolean }) {
  const update = useUpdateSettings()
  // Its meetings wait for the model while that is downloaded, so it can be the default already.
  const coming = useSummaryModel(status.name === 'local' && status.included !== false).data?.phase != null
  const possible = status.usable || (status.name === 'local' && coming)
  const name = choiceName(status.name, status)
  const titleId = `engine-${status.name}-title`
  return (
    <section id={`engine-${status.name}`} className={engineStyles.card} aria-labelledby={titleId}>
      <div className={engineStyles.head}>
        <h3 id={titleId} className={engineStyles.name}>
          {name}
        </h3>
        {isDefault ? (
          <span className={engineStyles.defaultMark}>
            <Icon name="check" size={13} />
            Default
          </span>
        ) : (
          <Button
            size="sm"
            variant="ghost"
            disabled={!possible || update.isPending}
            title={possible ? undefined : 'Set this engine up first.'}
            aria-label={`Use ${name} as default`}
            onClick={() => update.mutate({ default_engine: status.name })}
          >
            Use as default
          </Button>
        )}
      </div>
      <EngineLines status={status} />
      {update.error && <p className={engineStyles.error}>Not saved: {errorText(update.error)}</p>}
      <EngineSetup status={status} />
    </section>
  )
}

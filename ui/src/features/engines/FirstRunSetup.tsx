import { useEffect, useId, useRef, useState } from 'react'
import { errorText } from '../../api/errors'
import { useCompleteSetup, useEngines, useSettings, useSummaryModel } from '../../api/queries'
import type { EngineName, SetupStatus } from '../../api/types'
import { Button } from '../../components/Button'
import { cx } from '../../lib/cx'
import { choiceName, findEngine, setupOrder } from '../../lib/engines'
import { soundTo } from '../../lib/speechService'
import controls from '../../styles/controls.module.css'
import page from '../settings/SettingsPage.module.css'
import { SidebarButton } from '../sidebar/Sidebar'
import { EngineLines, EngineSetup } from './EngineSetup'
import { SpeechModelDownload } from './SpeechModelDownload'
import styles from './FirstRun.module.css'
import { keyStore } from '../../lib/system'

const NEEDS: Record<EngineName, string> = {
  claude_api: 'Needs your own Claude API key.',
  openai: 'OpenAI, OpenRouter, Groq, Mistral or a program on this PC. Most need a key.',
  ollama: 'Free, and needs no key. Needs a separate install and a fairly powerful PC.',
  local: 'Free, and needs no key. One download of 10 GB.',
}

interface Props {
  setup: SetupStatus
  /** Finished: the engine is the default now. */
  onDone: (engine: EngineName) => void
  /** Hides the screen until the app starts again. */
  onLater: () => void
}

/** The model on this PC, which needs no account, unless the PC is too small for it or the default engine is ready. */
function firstChoice(setup: SetupStatus): EngineName {
  if (findEngine(setup.engines, setup.default_engine)?.usable) return setup.default_engine
  return setupOrder(setup.engines).find((name) => findEngine(setup.engines, name)) ?? setup.default_engine
}

/** Shown in the main area until a first engine is chosen; the sidebar stays usable beside it. */
export function FirstRunSetup({ setup, onDone, onLater }: Props) {
  const engines = useEngines().data ?? setup.engines
  const [chosen, setChosen] = useState<EngineName>(() => firstChoice(setup))
  const complete = useCompleteSetup()
  const service = soundTo(useSettings().data)
  const heading = useRef<HTMLHeadingElement>(null)
  const id = useId()
  const status = findEngine(engines, chosen)
  const name = choiceName(chosen, status)
  const [checking, setChecking] = useState<EngineName | null>(null)
  const local = chosen === 'local' && status?.included !== false
  const coming = useSummaryModel(local).data?.phase != null
  const ready = (status?.usable === true && checking !== chosen) || (local && coming)
  const blocked = !ready || complete.isPending

  useEffect(() => heading.current?.focus(), [])

  return (
    <div className={page.page}>
      <div className={page.bar}>
        <SidebarButton />
      </div>
      <div className={page.scroll}>
        <div className={page.reading}>
          <h1 ref={heading} className={styles.title} tabIndex={-1}>
            Choose a summary engine
          </h1>
          <p className={styles.intro}>
            {service ? `${service.name} turns your meetings into text.` : 'Meetings are transcribed on this PC.'} An engine then writes the
            summary from the transcript and your notes. Pick one and set it up; you can change it later in Settings.
          </p>
          <p className={styles.intro}>
            <strong>Before you record:</strong> tell the other participants that the meeting is recorded. For work
            meetings, and for meetings with people outside your organisation, check what your employer allows,
            both for recording and for sending the text to an engine that is not on this PC.
          </p>

          <fieldset className={styles.choices}>
            <legend className="visually-hidden">Summary engine</legend>
            {setupOrder(engines).map((engine) => {
              const s = findEngine(engines, engine)
              if (!s) return null
              const nameId = `${id}-${engine}-name`
              const textId = `${id}-${engine}-text`
              return (
                <label key={engine} className={cx(styles.choice, chosen === engine && styles.chosen)}>
                  <input
                    type="radio"
                    name={`${id}-engine`}
                    className={controls.radio}
                    checked={chosen === engine}
                    aria-labelledby={nameId}
                    aria-describedby={textId}
                    onChange={() => {
                      setChosen(engine)
                      complete.reset()
                    }}
                  />
                  <span id={nameId} className={styles.choiceName}>
                    {choiceName(engine, s)}
                  </span>
                  <span id={textId} className={styles.choiceText}>
                    <EngineLines status={s} />
                    {s.included !== false && <span className={styles.needs}>{NEEDS[engine]}</span>}
                  </span>
                </label>
              )
            })}
          </fieldset>

          {status && (
            <section className={styles.setup} aria-labelledby={`${id}-setup`}>
              <h2 id={`${id}-setup`} className={styles.setupTitle}>
                {chosen === 'local' ? 'Summaries on this PC' : `Set up ${name}`}
              </h2>
              <EngineSetup key={chosen} status={status} onChecking={(on) => setChecking((now) => (on ? chosen : now === chosen ? null : now))} />
            </section>
          )}

          <SpeechModelDownload setup={setup} />

          <div className={styles.finish}>
            {/* aria-disabled, not disabled: the button stays focusable, so its note can be reached. */}
            <Button
              variant="primary"
              aria-disabled={blocked ? true : undefined}
              aria-describedby={ready ? undefined : `${id}-finish-note`}
              onClick={() => {
                if (blocked) return
                complete.mutate(chosen, { onSuccess: () => onDone(chosen) })
              }}
            >
              {complete.isPending ? 'Finishing…' : 'Finish'}
            </Button>
            <Button variant="ghost" onClick={onLater}>
              Set up later
            </Button>
            {local && coming && !status?.usable && (
              <p className={styles.finishNote}>You can finish now. Meetings you record meanwhile get their summary when the model is here.</p>
            )}
            {status && !ready && (
              <p id={`${id}-finish-note`} className={styles.finishNote}>
                Finish is possible once{' '}
                {local ? 'the download has started' : status.usable ? 'the key is checked' : `${name} is ready`}.
              </p>
            )}
            {complete.error && (
              <p className={styles.error} role="alert">
                Not finished: {errorText(complete.error)}
              </p>
            )}
          </div>
          <p className={styles.keys}>
            Keys are kept in {keyStore()} on this PC. Nothing is shared with anyone else who uses the app.
          </p>
        </div>
      </div>
    </div>
  )
}

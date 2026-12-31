import { useRef, useState, type RefObject } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError, errorText } from '../../api/errors'
import {
  engineModels,
  keys,
  saveEngineKey,
  storeEngine,
  testEngine,
  useSettings,
  useUpdateEngine,
  useUpdateSettings,
  type KeyEngineName,
} from '../../api/queries'
import type { EngineModel, EnginePatch, EngineStatus } from '../../api/types'
import { Advanced } from '../../components/Advanced'
import { Button } from '../../components/Button'
import { Field } from '../../components/Field'
import { Icon } from '../../components/Icon'
import { cx } from '../../lib/cx'
import { ownDisplayName, readyText, whereText } from '../../lib/engines'
import controls from '../../styles/controls.module.css'
import { isPhone } from '../../lib/system'
import { CLAUDE_GUIDE, findService, ollamaGuide, SERVICES, type Service } from '../../lib/services'
import { KeyField } from './KeyField'
import { LocalSetup } from './LocalSetup'
import { ModelField } from './ModelField'
import { ServiceGuide } from './ServiceGuide'
import { useTypedValue, type TypedValue } from './useTypedValue'
import styles from './Engines.module.css'

/** Where the text goes and whether the engine is ready, in words. */
export function EngineLines({ status }: { status: EngineStatus }) {
  // Nothing chosen yet; the service says it in terms of an address.
  const unset = status.name === 'openai' && !status.base_url
  const where = unset ? 'Sent to the service you choose' : whereText(status)
  return (
    <ul className={styles.lines}>
      <li className={styles.line}>
        <Icon name={status.is_local ? 'computer' : 'cloud'} size={15} />
        <span>{where}</span>
      </li>
      <li className={cx(styles.line, !status.usable && styles.trouble)}>
        <span className={cx(styles.dot, status.usable ? styles.ready : styles.notReady)} aria-hidden="true" />
        <span>
          {unset ? 'No service is chosen.' : readyText(status)}
          {status.usable && status.note ? ` ${status.note}` : ''}
        </span>
      </li>
    </ul>
  )
}

type FieldName = keyof EnginePatch | 'ollama_url'
type Pending = Set<Promise<boolean>>

function track(pending: Pending, answer: Promise<boolean>) {
  pending.add(answer)
  void answer.then(() => pending.delete(answer))
}

/** Waits for all of it, and for what is added meanwhile. Says whether all of it was saved. */
async function allSaved(all: Pending[]) {
  let ok = true
  while (all.some((pending) => pending.size > 0)) {
    if ((await Promise.all(all.flatMap((pending) => [...pending]))).includes(false)) ok = false
  }
  return ok
}

// A bigger context costs nothing by itself, but the summary's quality and the wait suffer past this.
const MAX_CONTEXT_TOKENS = 200_000
const DEFAULT_CONTEXT_TOKENS = 32_768
const MIN_CONTEXT_TOKENS = 4096

/** The fields, key and test of one engine; the same in Settings and in the first-run setup. */
export function EngineSetup(props: { status: EngineStatus; onChecking?: (checking: boolean) => void }) {
  const { status } = props
  if (status.included === false) {
    return (
      <div className={styles.setup}>
        <p className={styles.status}>{readyText(status)}</p>
      </div>
    )
  }
  return status.name === 'local' ? <LocalSetup /> : <ServiceSetup {...props} />
}

function ServiceSetup({ status, onChecking }: {
  status: EngineStatus
  /** A new key is being checked, or that is over: until then the engine only looks ready. */
  onChecking?: (checking: boolean) => void
}) {
  // One polite live line per engine. A field error already shows under its field, so it is only read out.
  const [message, setMessage] = useState<{ text: string; failed: boolean; quiet?: boolean } | null>(null)
  const announce = (text: string, failed = false, quiet = false) => setMessage({ text, failed, quiet })
  const update = useUpdateEngine(status.name)
  const updateSettings = useUpdateSettings()
  const settings = useSettings()
  const [testing, setTesting] = useState(false)
  // Another service than the known ones: chosen here, until its address turns out to be that of a known one.
  const [another, setAnother] = useState(false)
  // The service clicked last, shown at once. The answer can take seconds: it comes after a look for the
  // models, and Windows is slow to say that nothing answers on this PC.
  const [choosing, setChoosing] = useState<Service | null>(null)
  const [notChosen, setNotChosen] = useState<string | null>(null)
  const next = useRef<Service | null>(null)
  const saving = useRef(false)
  // Whether that save is on its way, and not waiting for another one.
  const choiceSent = useRef(false)
  // Counts the services chosen from the buttons, see `useTypedValue`.
  const choices = useRef(0)
  // What has not been answered yet: the saves of the fields, that of a key with its check, and that of a chosen
  // service. Each says whether it was saved. A service waits for the fields, a key for both, and Test for all.
  const saves = useRef<Pending>(new Set())
  const keySaves = useRef<Pending>(new Set())
  const choiceSaves = useRef<Pending>(new Set())
  const root = useRef<HTMLDivElement>(null)
  const addressInput = useRef<HTMLInputElement>(null)
  const queryClient = useQueryClient()
  /** The status after the last answer, which can come before the page shows it. */
  const latest = () => queryClient.getQueryData<EngineStatus[]>(keys.engines)?.find((e) => e.name === status.name) ?? status

  const trackSave = (answer: Promise<boolean>) => track(saves.current, answer)
  // Kept here and not in their fields, which can move to another place on the page when the address is saved.
  const address = useTypedValue({ saved: status.base_url ?? '', track: trackSave, choices })
  const ownName = useTypedValue({ saved: ownDisplayName(status), track: trackSave, choices })

  /** For a save that no field follows. */
  const followed = (answer: Promise<string | null>) => {
    trackSave(answer.then((problem) => problem === null))
    return answer
  }

  /** Resolves to what is wrong with the value, for the field to show, or null when it is saved. */
  const save = (field: FieldName, sent: Promise<unknown>) => {
    return sent.then(
      () => {
        announce('Saved.')
        return null
      },
      (e: unknown) => {
        const error = e instanceof ApiError ? (e.fields[field] ?? e.message) : errorText(e)
        announce(`Not saved: ${error}`, true, true)
        return error
      },
    )
  }

  /** Saves one field, with what follows from it. */
  const saveEngine = (field: keyof EnginePatch, patch: EnginePatch) =>
    // The patch may hold what was typed into the address; nothing keeps it after the answer.
    save(field, update.mutateAsync(patch).finally(() => update.reset()))

  const saveOllamaUrl = (value: string) => save('ollama_url', updateSettings.mutateAsync({ ollama_url: value }))

  const saveContext = (text: string) => {
    const number = Number(text)
    if (!Number.isInteger(number) || text.trim() === '') {
      return save('context_tokens', Promise.reject(new Error('Enter a whole number of tokens.')))
    }
    return saveEngine('context_tokens', { context_tokens: number })
  }

  const chooseService = (service: Service) => {
    setAnother(false)
    setNotChosen(null)
    // Its address takes the place of the one that was typed, which may be on its way already.
    const typedSent = address.isSending()
    address.drop()
    if (status.base_url === service.url && !saving.current && !typedSent) {
      if (other) ownName.forget()
      return
    }
    choices.current++
    ownName.drop()
    setChoosing(service)
    next.current = service
    // One at a time, so that a slow answer never comes after, and replaces, that of a later choice.
    if (saving.current) return
    saving.current = true
    track(choiceSaves.current, saveChoices())
  }

  const takeNext = () => {
    const service = next.current
    next.current = null
    return service
  }

  /** Saves the service chosen last. Says whether it was saved. */
  const saveChoices = async () => {
    let error: string | null = null
    while (next.current) {
      // What is still being saved belongs to the service before; its answer would show that one again.
      await allSaved([saves.current])
      const chosen = takeNext()
      // "Another service" was pressed meanwhile.
      if (!chosen) break
      const { url, name } = chosen
      // Back to the one that is saved, as the address typed meanwhile was refused.
      if (latest().base_url === url) {
        error = null
        continue
      }
      choiceSent.current = true
      // The old service's model means nothing at the new one.
      error = await followed(saveEngine('base_url', { base_url: url, display_name: name, model: '' }))
      choiceSent.current = false
    }
    saving.current = false
    setChoosing(null)
    setNotChosen(error)
    return error === null
  }

  const chooseAnother = () => {
    next.current = null
    setChoosing(null)
    // The fields go to another place on the page, and an error about the service before does not follow them.
    if (!other) {
      address.forget()
      ownName.forget()
    }
    setAnother(true)
  }

  const saveAddress = async (url: string) => {
    // Away from a known service, also one that is still being saved: its name and model do not go along.
    const leaving = choiceSent.current || findService(latest())
    setNotChosen(null)
    const error = await saveEngine('base_url', { base_url: url, ...(leaving && { display_name: '', model: '' }) })
    // Without this the fields of an own service would go away until the new status is shown. The address is stored
    // without a slash at the end, so what was typed does not tell.
    const stored = latest()
    if (error === null && (!stored.base_url || findService(stored))) setAnother(false)
    return error
  }

  const saveModel = (name: string, model: EngineModel | undefined, of = latest()) => {
    // A server on this PC has the context size it was started with, whatever the model could do.
    const sized = model && of.name === 'openai' && !of.is_local
    const tokens = Math.min(model?.context_tokens ?? DEFAULT_CONTEXT_TOKENS, MAX_CONTEXT_TOKENS)
    return saveEngine('model', { model: name, ...(sized && { context_tokens: Math.max(tokens, MIN_CONTEXT_TOKENS) }) })
  }

  /** The key is for the address on the screen now. The service refuses it when that one is not saved. */
  const saveKey = (name: KeyEngineName, key: string) => {
    const shown = addressInput.current?.value
    const sent = allSaved([saves.current, choiceSaves.current]).then(() => saveEngineKey(name, key, shown))
    const checked = sent.then(
      async (saved) => {
        const now = queryClient.getQueryData<EngineStatus[]>(keys.engines)?.find((e) => e.name === name)
        // Another service was chosen while this one answered: nothing to show or check, only to ask again.
        if (now && now.base_url !== saved.base_url) {
          void queryClient.invalidateQueries({ queryKey: keys.engines })
          return true
        }
        onChecking?.(true)
        storeEngine(queryClient, saved)
        try {
          await checkKey(saved)
        } finally {
          onChecking?.(false)
        }
        return true
      },
      () => false,
    )
    track(keySaves.current, checked)
    return sent
  }

  /** Asks the service for its models: that costs nothing, and says whether it accepts the key. */
  const checkKey = async (saved: EngineStatus) => {
    announce('Key saved. Checking it…')
    try {
      const list = await queryClient.query({ ...engineModels(saved), staleTime: 0 })
      if (list.reason) {
        announce(`Key saved, but the check failed: ${list.reason}`, true)
        // The service may have refused the key, and the engine is not ready then.
        await queryClient.invalidateQueries({ queryKey: keys.engines })
        return
      }
      const now = queryClient.getQueryData<EngineStatus[]>(keys.engines)?.find((e) => e.name === saved.name)
      // Another service was chosen while this one answered.
      if (now && now.base_url !== saved.base_url) return
      const suggested = saved.model ? undefined : list.models.find((m) => m.recommended)
      if (suggested && (await followed(saveModel(suggested.id, suggested, saved))) === null) {
        announce(`The key works. ${suggested.name} is chosen as the model.`)
      } else announce(saved.model ? 'The key works.' : 'The key works. Now choose a model.')
    } catch (e) {
      announce(`Key saved, but it could not be checked: ${errorText(e)}`, true)
    }
  }

  const forgetModels = () =>
    queryClient.removeQueries({ queryKey: keys.engineModels(status.name, status.base_url ?? '') })

  const checkAgain = () => {
    setMessage(null)
    void queryClient.invalidateQueries({ queryKey: keys.engines })
    void queryClient.invalidateQueries({ queryKey: keys.engineModels(status.name, status.base_url ?? '') })
  }

  const runTest = async () => {
    const waiting = 'Testing. This can take up to 30 seconds.'
    setTesting(true)
    announce(waiting)
    try {
      // It tests what was just chosen, and neither a late "Saved." nor the check of a key takes the place of its result.
      const saved = await allSaved([saves.current, keySaves.current, choiceSaves.current])
      // Every field that shows a refused value is marked as such, and what is saved is another one.
      if (!saved || root.current?.querySelector('[aria-invalid="true"]')) {
        announce('Not tested: something above is not saved.', true)
        return
      }
      announce(waiting)
      const result = await testEngine(status.name)
      const seconds = (result.elapsed_ms / 1000).toFixed(1)
      if (result.ok) announce(`Works (${seconds} s).`)
      else announce(`Did not work: ${result.reason ?? 'no reason was given.'}`, true)
    } catch (e) {
      announce(`The test could not run: ${errorText(e)}`, true)
    } finally {
      setTesting(false)
      // A test can find what the list said was ready no longer is, or the other way round.
      void queryClient.invalidateQueries({ queryKey: keys.engines })
    }
  }

  const model = <ModelField status={status} onSave={saveModel} track={trackSave} choices={choices} />
  const keyEngine = status.name === 'claude_api' || status.name === 'openai' ? status.name : null
  const key = keyEngine && (
    <KeyField
      status={status}
      name={keyEngine}
      announce={announce}
      onSave={(typed) => saveKey(keyEngine, typed)}
      onRemoved={forgetModels}
    />
  )
  const service = choosing ?? (status.name === 'openai' ? findService(status) : undefined)
  const other = another || (!service && Boolean(status.base_url))
  // An own address has its fields above the steps, a known one under Advanced. They stay where they are while the
  // address or the name is typed or saved: moving takes the focus away.
  const [above, setAbove] = useState(other)
  if (above !== other && address.draft === null && ownName.draft === null) setAbove(other)
  const guide =
    status.name === 'claude_api' ? CLAUDE_GUIDE : status.name === 'ollama' ? ollamaGuide() : other ? undefined : service?.guide
  // The status is still that of the service before while another is being chosen.
  const done = !choosing && (status.is_local ? status.usable : status.key_set === true)
  const steps = guide && (
    // Folded away again once its last step is done.
    <ServiceGuide key={`${service?.name ?? ''}-${String(done)}`} guide={guide} open={!done} />
  )

  const addressField = (
    <EngineInput
      label="Address"
      hint={`Any address that answers like OpenAI; the service calls it the base URL. ${isPhone() ? 'It starts with https://.' : 'Plain http only on this PC.'}`}
      saved={status.base_url ?? ''}
      typed={address}
      placeholder="https://"
      input={addressInput}
      onSave={saveAddress}
    />
  )
  const displayName = (
    <EngineInput
      label="Display name"
      hint="Shown instead of the host name. Optional."
      saved={ownDisplayName(status)}
      typed={ownName}
      onSave={(v) => saveEngine('display_name', { display_name: v })}
    />
  )
  // Nothing to fill in or test before a service is chosen.
  const chosen = status.name !== 'openai' || other || service !== undefined

  return (
    <div className={styles.setup} ref={root}>
      {status.name === 'openai' && (
        <div className={styles.key}>
          <div className={styles.presets} role="group" aria-label="Service">
            {SERVICES.filter((s) => !isPhone() || s.name !== 'LM Studio').map((s) => (
              <Button
                key={s.name}
                size="sm"
                variant="secondary"
                aria-pressed={!other && s === service}
                onClick={() => chooseService(s)}
              >
                {s.name === 'LM Studio' ? 'LM Studio (this PC)' : s.name}
              </Button>
            ))}
            <Button size="sm" variant="secondary" aria-pressed={other} onClick={chooseAnother}>
              Another service
            </Button>
          </div>
          <p className={styles.status}>
            {!chosen ? 'Choose a service to see the steps.' : other ? 'A service or program that answers like OpenAI.' : service?.about}
            {!choosing && status.key_set && ' Choosing another service removes the key saved here.'}
          </p>
          {!other && notChosen && <p className={styles.error}>Not saved: {notChosen}</p>}
        </div>
      )}
      {above && (
        <div className={styles.grid}>
          {addressField}
          {displayName}
        </div>
      )}
      {steps}
      {choosing && (
        <p className={styles.status} role="status">
          {choosing.name === 'LM Studio' ? 'Looking for LM Studio on this PC…' : `Choosing ${choosing.name}…`}
        </p>
      )}
      {chosen && !choosing && (
        <>
          {(other || !status.is_local) && key}
          {model}
          {status.name === 'openai' && (
            <Advanced>
              {!above && addressField}
              {!above && displayName}
              <EngineField
                label="Context size (tokens)"
                hint="How much the model reads at once, at least 4096. Filled in when you pick a model, if the service says it."
                saved={String(status.context_tokens ?? '')}
                track={trackSave}
                choices={choices}
                inputMode="numeric"
                onSave={saveContext}
              />
            </Advanced>
          )}
          {status.name === 'ollama' && settings.data && (
            <Advanced>
              <EngineField
                label="Ollama address"
                hint="Must be on this PC."
                saved={settings.data.ollama_url}
                track={trackSave}
                choices={choices}
                onSave={saveOllamaUrl}
              />
            </Advanced>
          )}
          <div className={styles.actions}>
            <Button size="sm" variant="secondary" aria-disabled={testing ? true : undefined} onClick={() => {
              if (!testing) void runTest()
            }}>
              {testing ? 'Testing…' : 'Test'}
            </Button>
            {status.is_local && (
              <Button size="sm" variant="secondary" onClick={checkAgain}>
                Check again
              </Button>
            )}
            {!message && (
              <p className={styles.status}>
                {status.is_local
                  ? 'Test asks the model for one word.'
                  : 'Test asks the model for one word, to check the key, the model and your credit there.'}
              </p>
            )}
            <p className={cx(styles.status, message?.failed && styles.statusFailed, message?.quiet && 'visually-hidden')} aria-live="polite">
              {message?.text ?? ''}
            </p>
          </div>
        </>
      )}
    </div>
  )
}

interface InputProps {
  label: string
  hint: string
  saved: string
  typed: TypedValue
  placeholder?: string
  inputMode?: 'numeric'
  input?: RefObject<HTMLInputElement | null>
  /** Resolves to null when saved, otherwise to what is wrong; the typed text stays on screen then. */
  onSave: (value: string) => Promise<string | null>
}

type FieldProps = Omit<InputProps, 'typed'> & Parameters<typeof useTypedValue>[0]

function EngineField({ track, choices, ...input }: FieldProps) {
  const typed = useTypedValue({ saved: input.saved, track, choices })
  return <EngineInput {...input} typed={typed} />
}

/** Saved when left or on Enter; an error from the service shows under the field. */
function EngineInput({ label, hint, saved, typed, placeholder, inputMode, input, onSave }: InputProps) {
  const { draft, error } = typed
  const commit = () => {
    if (draft !== null) typed.commit(draft, onSave)
  }
  return (
    <Field label={label} hint={hint}>
      {(id, describedBy) => (
        <>
          <input
            ref={input}
            id={id}
            className={controls.input}
            aria-describedby={cx(describedBy, error && `${id}-error`) || undefined}
            aria-invalid={error ? true : undefined}
            value={draft ?? saved}
            placeholder={placeholder}
            inputMode={inputMode}
            maxLength={300}
            spellCheck={false}
            autoComplete="off"
            onChange={(e) => typed.type(e.target.value)}
            onBlur={() => {
              // A refused value is sent again on Enter only, so that nothing moves under a click elsewhere.
              if (!error) commit()
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                commit()
              }
            }}
          />
          {error && (
            <p id={`${id}-error`} className={styles.error}>
              {error}
            </p>
          )}
        </>
      )}
    </Field>
  )
}

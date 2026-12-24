import { useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError, errorText } from '../../api/errors'
import { engineModels, keys, testEngine, useSettings, useUpdateEngine, useUpdateSettings } from '../../api/queries'
import type { EngineModel, EnginePatch, EngineStatus } from '../../api/types'
import { Advanced } from '../../components/Advanced'
import { Button } from '../../components/Button'
import { Field } from '../../components/Field'
import { Icon } from '../../components/Icon'
import { cx } from '../../lib/cx'
import { ownDisplayName, readyText, whereText } from '../../lib/engines'
import controls from '../../styles/controls.module.css'
import { CLAUDE_GUIDE, findService, ollamaGuide, SERVICES, type Service } from '../../lib/services'
import { KeyField } from './KeyField'
import { ModelField } from './ModelField'
import { ServiceGuide } from './ServiceGuide'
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

// A bigger context costs nothing by itself, but the summary's quality and the wait suffer past this.
const MAX_CONTEXT_TOKENS = 200_000
const DEFAULT_CONTEXT_TOKENS = 32_768
const MIN_CONTEXT_TOKENS = 4096

/** The fields, key and test of one engine; the same in Settings and in the first-run setup. */
export function EngineSetup({ status }: { status: EngineStatus }) {
  // One polite live line per engine. A field error already shows under its field, so it is only read out.
  const [message, setMessage] = useState<{ text: string; failed: boolean; quiet?: boolean } | null>(null)
  const announce = (text: string, failed = false, quiet = false) => setMessage({ text, failed, quiet })
  const [errors, setErrors] = useState<Partial<Record<FieldName, string>>>({})
  const update = useUpdateEngine(status.name)
  const updateSettings = useUpdateSettings()
  const settings = useSettings()
  const [testing, setTesting] = useState(false)
  // Another service than the known ones: chosen here before its address is typed.
  const [another, setAnother] = useState(false)
  // The service clicked last, shown at once. The answer can take seconds: it comes after a look for the
  // models, and Windows is slow to say that nothing answers on this PC.
  const [choosing, setChoosing] = useState<Service | null>(null)
  const next = useRef<Service | null>(null)
  const saving = useRef(false)
  // Saves that have not been answered yet; each says whether it worked.
  const saves = useRef(new Set<Promise<boolean>>())
  const queryClient = useQueryClient()

  const settle = (field: FieldName, error: string | null) => {
    setErrors((old) => ({ ...old, [field]: error ?? undefined }))
    if (error) announce(`Not saved: ${error}`, true, true)
    else announce('Saved.')
  }
  const problem = (field: FieldName, e: unknown) =>
    e instanceof ApiError ? (e.fields[field] ?? e.message) : errorText(e)

  const save = (field: FieldName, sent: Promise<unknown>) => {
    const answer = sent.then(
      () => {
        settle(field, null)
        return true
      },
      (e: unknown) => {
        settle(field, problem(field, e))
        return false
      },
    )
    saves.current.add(answer)
    void answer.then(() => saves.current.delete(answer))
    return answer
  }

  /** Saves one field, with what follows from it; an error shows at that field. */
  const saveEngine = (field: keyof EnginePatch, patch: EnginePatch) =>
    // The patch may hold what was typed into the address; nothing keeps it after the answer.
    save(field, update.mutateAsync(patch).finally(() => update.reset()))

  const saveOllamaUrl = (value: string) => save('ollama_url', updateSettings.mutateAsync({ ollama_url: value }))

  const saveContext = (text: string) => {
    const number = Number(text)
    if (!Number.isInteger(number) || text.trim() === '') {
      settle('context_tokens', 'Enter a whole number of tokens.')
      return Promise.resolve(false)
    }
    return saveEngine('context_tokens', { context_tokens: number })
  }

  const chooseService = async (service: Service) => {
    setAnother(false)
    if (status.base_url === service.url && !saving.current) return
    setChoosing(service)
    next.current = service
    // One at a time, so that a slow answer never comes after, and replaces, that of a later choice.
    if (saving.current) return
    saving.current = true
    while (next.current) {
      const { url, name } = next.current
      next.current = null
      // The old service's model means nothing at the new one.
      await saveEngine('base_url', { base_url: url, display_name: name, model: '' })
    }
    saving.current = false
    setChoosing(null)
  }

  const chooseAnother = () => {
    next.current = null
    setChoosing(null)
    setAnother(true)
  }

  const saveAddress = async (address: string) => {
    // Away from a known service: its name and model do not go along.
    const ok = await saveEngine('base_url', { base_url: address, ...(service && { display_name: '', model: '' }) })
    if (ok) setAnother(false)
    return ok
  }

  const saveModel = (name: string, model: EngineModel | undefined, of = status) => {
    // A server on this PC has the context size it was started with, whatever the model could do.
    const sized = model && of.name === 'openai' && !of.is_local
    const tokens = Math.min(model?.context_tokens ?? DEFAULT_CONTEXT_TOKENS, MAX_CONTEXT_TOKENS)
    return saveEngine('model', { model: name, ...(sized && { context_tokens: Math.max(tokens, MIN_CONTEXT_TOKENS) }) })
  }

  /** Asks the service for its models: that costs nothing, and says whether it accepts the key. */
  const checkKey = async (saved: EngineStatus) => {
    announce('Key saved. Checking it…')
    try {
      const list = await queryClient.query({ ...engineModels(saved), staleTime: 0 })
      if (list.reason) {
        announce(`Key saved, but the check failed: ${list.reason}`, true)
        return
      }
      const now = queryClient.getQueryData<EngineStatus[]>(keys.engines)?.find((e) => e.name === saved.name)
      // Another service was chosen while this one answered.
      if (now && now.base_url !== saved.base_url) return
      const suggested = saved.model ? undefined : list.models.find((m) => m.recommended)
      if (suggested && (await saveModel(suggested.id, suggested, saved))) {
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
      // It tests what was just chosen, and a late "Saved." does not take the place of its result.
      if ((await Promise.all(saves.current)).includes(false)) {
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

  const errorOf = (name: FieldName) => ({
    error: errors[name] ?? null,
    onClear: () => setErrors((old) => ({ ...old, [name]: undefined })),
  })
  const model = (
    <ModelField
      // A list, or something half typed, belongs to one service.
      key={status.base_url}
      status={status}
      error={errors.model ?? null}
      onClear={() => setErrors((old) => ({ ...old, model: undefined }))}
      onSave={saveModel}
    />
  )
  const key = status.name === 'claude_api' || status.name === 'openai' ? (
    <KeyField
      status={status}
      name={status.name}
      announce={announce}
      onSaved={(saved) => void checkKey(saved)}
      onRemoved={forgetModels}
    />
  ) : null
  const service = choosing ?? (status.name === 'openai' ? findService(status) : undefined)
  const other = another || (!service && Boolean(status.base_url))
  const guide =
    status.name === 'claude_api' ? CLAUDE_GUIDE : status.name === 'ollama' ? ollamaGuide() : other ? undefined : service?.guide
  // The status is still that of the service before while another is being chosen.
  const done = !choosing && (status.is_local ? status.usable : status.key_set === true)
  const steps = guide && (
    // Folded away again once its last step is done.
    <ServiceGuide key={`${service?.name ?? ''}-${String(done)}`} guide={guide} open={!done} />
  )

  if (status.included === false) {
    return (
      <div className={styles.setup}>
        <p className={styles.status}>{readyText(status)}</p>
      </div>
    )
  }

  const address = (
    <EngineField
      {...errorOf('base_url')}
      label="Address"
      hint="Any address that answers like OpenAI; the service calls it the base URL. Plain http only on this PC."
      saved={status.base_url ?? ''}
      placeholder="https://"
      onSave={saveAddress}
    />
  )
  const displayName = (
    <EngineField
      {...errorOf('display_name')}
      label="Display name"
      hint="Shown instead of the host name. Optional."
      saved={ownDisplayName(status)}
      onSave={(v) => saveEngine('display_name', { display_name: v })}
    />
  )
  // Nothing to fill in or test before a service is chosen.
  const chosen = status.name !== 'openai' || other || service !== undefined

  return (
    <div className={styles.setup}>
      {status.name === 'openai' && (
        <div className={styles.key}>
          <div className={styles.presets} role="group" aria-label="Service">
            {SERVICES.map((s) => (
              <Button
                key={s.name}
                size="sm"
                variant="secondary"
                aria-pressed={!other && s === service}
                onClick={() => void chooseService(s)}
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
          {!other && errors.base_url && <p className={styles.error}>Not saved: {errors.base_url}</p>}
        </div>
      )}
      {other && (
        <div className={styles.grid}>
          {address}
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
              {!other && address}
              {!other && displayName}
              <EngineField
                {...errorOf('context_tokens')}
                label="Context size (tokens)"
                hint="How much the model reads at once, at least 4096. Filled in when you pick a model, if the service says it."
                saved={String(status.context_tokens ?? '')}
                inputMode="numeric"
                onSave={saveContext}
              />
            </Advanced>
          )}
          {status.name === 'ollama' && settings.data && (
            <Advanced>
              <EngineField
                {...errorOf('ollama_url')}
                label="Ollama address"
                hint="Must be on this PC."
                saved={settings.data.ollama_url}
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

interface FieldProps {
  label: string
  hint: string
  saved: string
  error: string | null
  placeholder?: string
  inputMode?: 'numeric'
  /** Resolves true when saved; the typed text stays on screen when not. */
  onSave: (value: string) => Promise<boolean>
  onClear: () => void
}

/** Saved when left or on Enter; an error from the service shows under the field. */
function EngineField({ label, hint, saved, error, placeholder, inputMode, onSave, onClear }: FieldProps) {
  const [draft, setDraft] = useState<string | null>(null)
  // Enter and the blur after it would otherwise send the same value twice.
  const sending = useRef(false)
  const commit = async () => {
    if (draft === null || sending.current) return
    const value = draft.trim()
    if (value === saved.trim()) {
      setDraft(null)
      onClear()
      return
    }
    sending.current = true
    const ok = await onSave(value)
    sending.current = false
    if (ok) setDraft(null)
  }
  return (
    <Field label={label} hint={hint}>
      {(id, describedBy) => (
        <>
          <input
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
            onChange={(e) => setDraft(e.target.value)}
            onBlur={() => void commit()}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                void commit()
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

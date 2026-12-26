import { useEffect, useId, useRef, useState, type SubmitEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError, errorText } from '../../api/errors'
import { keys, removeEngineKey, storeEngine, type KeyEngineName } from '../../api/queries'
import type { EngineStatus } from '../../api/types'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Popover } from '../../components/Popover'
import { cx } from '../../lib/cx'
import controls from '../../styles/controls.module.css'
import bar from '../meeting/MeetingTopBar.module.css'
import fieldStyles from '../../components/Field.module.css'
import styles from './Engines.module.css'
import { keyStore } from '../../lib/system'

interface Props {
  status: EngineStatus
  name: KeyEngineName
  /** Says it in the engine's live line; quiet when the text already shows next to the field. */
  announce: (text: string, failed?: boolean, quiet?: boolean) => void
  /** Rejects when the key is not saved; it stays on screen then. */
  onSave: (key: string) => Promise<unknown>
  onRemoved: () => void
}

type Focus = 'input' | 'replace' | null

/**
 * Write-only: the key lives in this input's state until it is sent, and is never read back. It is
 * sent with a plain request, not a mutation, so no cache ever holds it.
 */
export function KeyField({ status, name, announce, onSave, onRemoved }: Props) {
  const queryClient = useQueryClient()
  const id = useId()
  const [value, setValue] = useState('')
  const [replacing, setReplacing] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const replaceButton = useRef<HTMLButtonElement>(null)
  const removeButton = useRef<HTMLButtonElement>(null)
  const anchor = useRef<HTMLDivElement>(null)
  // The element to focus once the next render has put it on the page.
  const focusNext = useRef<Focus>(null)

  // The new status may come a render later than the local state, so this waits for the element.
  useEffect(() => {
    const target = focusNext.current
    const element = target === 'input' ? input.current : target === 'replace' ? replaceButton.current : null
    if (!element) return
    focusNext.current = null
    element.focus()
  })

  const needsAddress = name === 'openai' && !status.base_url
  const keySet = status.key_set === true
  // An environment key cannot be removed here; a saved key takes its place.
  const fromEnv = status.key_from_env === true
  const showInput = !keySet || replacing
  const hintId = `${id}-hint`
  const errorId = `${id}-error`
  const hint = needsAddress
    ? 'Choose the service first: the key belongs to its address.'
    : name === 'openai' && status.host
      ? status.is_local
        ? `Kept in ${keyStore()} and sent only to ${status.host}. A server on this PC often needs no key.`
        : `Kept in ${keyStore()} and sent only to ${status.host}.`
      : name === 'claude_api'
        ? `Kept in ${keyStore()} and sent only to api.anthropic.com. Use a key made for this app alone, with a monthly spend limit, and delete it in the Claude Console when you stop using the app.`
        : `Kept in ${keyStore()} and used only for this engine.`

  const save = async (event: SubmitEvent) => {
    event.preventDefault()
    const key = value.trim()
    if (!key || busy) return
    setBusy(true)
    setError(null)
    try {
      await onSave(key)
      setValue('')
      setReplacing(false)
      focusNext.current = 'replace'
    } catch (e) {
      const text = e instanceof ApiError ? (e.fields.key ?? e.message) : errorText(e)
      setError(text)
      announce(`Key not saved: ${text}`, true, true)
      // The service uses another address than the window shows.
      if (e instanceof ApiError && e.status === 409) void queryClient.invalidateQueries({ queryKey: keys.engines })
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    setBusy(true)
    setError(null)
    try {
      const next = await removeEngineKey(name)
      setConfirming(false)
      setReplacing(false)
      focusNext.current = 'input'
      storeEngine(queryClient, next)
      announce('Key removed.')
      onRemoved()
    } catch (e) {
      setError(`Not removed: ${errorText(e)}`)
    } finally {
      setBusy(false)
    }
  }

  if (!showInput) {
    return (
      <div className={styles.key}>
        <span className={fieldStyles.label}>API key</span>
        <div className={styles.keySaved}>
          <p className={styles.keySavedText}>
            {status.needs_choice
              ? 'Found a key in ANTHROPIC_API_KEY. New meetings use it once you choose this engine.'
              : fromEnv
                ? 'Uses the key in ANTHROPIC_API_KEY.'
                : 'A key is saved.'}
          </p>
          <Button
            ref={replaceButton}
            size="sm"
            variant="secondary"
            onClick={() => {
              setReplacing(true)
              setError(null)
              focusNext.current = 'input'
            }}
          >
            {fromEnv ? 'Save a key' : 'Replace'}
          </Button>
          {!fromEnv && (
            <div className={floating.anchor} ref={anchor}>
              <Button
                icon="trash"
                ref={removeButton}
                size="sm"
                variant="ghost"
                aria-haspopup="dialog"
                aria-expanded={confirming}
                onClick={() => setConfirming(!confirming)}
              >
                Remove
              </Button>
              {confirming && (
                <Popover label="Remove the saved key?" anchor={anchor} trigger={removeButton} align="end" onClose={() => setConfirming(false)}>
                  <div className={bar.confirm}>
                    <p className={bar.confirmTitle}>Remove the saved key?</p>
                    <p className={bar.confirmText}>Summaries with this engine stop working until a new key is saved.</p>
                    <div className={bar.confirmActions}>
                      <Button
                        size="sm"
                        variant="ghost"
                        data-autofocus
                        onClick={() => {
                          setConfirming(false)
                          removeButton.current?.focus()
                        }}
                      >
                        Cancel
                      </Button>
                      <Button size="sm" variant="danger" disabled={busy} onClick={() => void remove()}>
                        Remove
                      </Button>
                    </div>
                  </div>
                </Popover>
              )}
            </div>
          )}
        </div>
        <p className={fieldStyles.hint}>{hint}</p>
        {error && (
          <p className={styles.error} role="alert">
            {error}
          </p>
        )}
      </div>
    )
  }

  return (
    <form className={styles.key} onSubmit={(e) => void save(e)}>
      <label htmlFor={id} className={fieldStyles.label}>
        {replacing ? 'New API key' : 'API key'}
      </label>
      <div className={styles.keyInput}>
        <input
          ref={input}
          id={id}
          type="password"
          className={controls.input}
          aria-describedby={cx(hintId, error && errorId)}
          aria-invalid={error ? true : undefined}
          value={value}
          disabled={needsAddress}
          readOnly={busy}
          placeholder="Paste the key"
          autoComplete="off"
          spellCheck={false}
          onChange={(e) => {
            setValue(e.target.value)
            setError(null)
          }}
        />
        <Button type="submit" size="sm" variant="primary" disabled={!value.trim() || busy || needsAddress}>
          {busy ? 'Saving…' : 'Save key'}
        </Button>
        {replacing && (
          <Button
            size="sm"
            variant="ghost"
            disabled={busy}
            onClick={() => {
              setReplacing(false)
              setValue('')
              setError(null)
              focusNext.current = 'replace'
            }}
          >
            Cancel
          </Button>
        )}
      </div>
      <p id={hintId} className={fieldStyles.hint}>
        {hint}
      </p>
      {error && (
        <p id={errorId} className={styles.error}>
          {error}
        </p>
      )}
    </form>
  )
}

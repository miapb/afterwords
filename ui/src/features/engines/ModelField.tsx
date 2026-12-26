import { useEffect, useId, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { errorText } from '../../api/errors'
import { keys, useEngineModels } from '../../api/queries'
import type { EngineModel, EngineStatus } from '../../api/types'
import combobox from '../../components/NameCombobox.module.css'
import { Icon } from '../../components/Icon'
import { Field } from '../../components/Field'
import { cx } from '../../lib/cx'
import controls from '../../styles/controls.module.css'
import styles from './Engines.module.css'

interface Props {
  status: EngineStatus
  /** `model` is the entry of the list, when the name is in it. Resolves to null when saved, or to what is wrong. */
  onSave: (name: string, model: EngineModel | undefined) => Promise<string | null>
}

/** The service can be asked for its models: it has its key, or runs on this PC. */
function canList(status: EngineStatus): boolean {
  if (status.name === 'ollama') return true
  if (status.name === 'openai' && !status.base_url) return false
  return status.key_set === true || status.is_local
}

/**
 * The model, picked from what the service offers. The list is asked for when the field is opened, not
 * before, and any name can still be typed: a list can fail, or leave a model out.
 */
export function ModelField({ status, onSave }: Props) {
  const [asked, setAsked] = useState(false)
  const possible = canList(status)
  const query = useEngineModels(status, possible && asked)
  const models = query.data?.models ?? []
  const failed = query.data?.reason ?? (query.error ? errorText(query.error) : null)
  const queryClient = useQueryClient()
  const reason = query.data?.reason
  // The service may have refused the key just now, and the engine is not ready then.
  useEffect(() => {
    if (reason) void queryClient.invalidateQueries({ queryKey: keys.engines })
  }, [reason, queryClient])
  const [draft, setDraft] = useState<string | null>(null)
  const [refused, setRefused] = useState<string | null>(null)
  // It is about what was typed, and a saved value never has one.
  const error = draft === null || draft.trim() === status.model.trim() ? null : refused
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const listId = useId()
  // Enter and the blur after it would otherwise send the same value twice.
  const sending = useRef(false)

  // An address can be saved after the person came here: the open list and what is being typed stay. The rest
  // belongs to the old service. The new one, which gets the key, is only asked for its models when the list is open.
  const [address, setAddress] = useState(status.base_url)
  if (address !== status.base_url) {
    setAddress(status.base_url)
    if (!open) setDraft(null)
    setActive(-1)
    setAsked(open)
  }

  const wanted = (draft ?? '').trim().toLocaleLowerCase()
  const shown = wanted
    ? models.filter((m) => m.id.toLocaleLowerCase().includes(wanted) || m.name.toLocaleLowerCase().includes(wanted))
    : models
  const listed = open && shown.length > 0
  const current = listed ? shown[active] : undefined
  const saved = models.find((m) => m.id === status.model)

  const save = async (value: string) => {
    if (sending.current) return
    const name = value.trim()
    setRefused(null)
    if (name === status.model.trim()) {
      setDraft(null)
      return
    }
    sending.current = true
    const problem = await onSave(name, models.find((m) => m.id === name))
    sending.current = false
    setRefused(problem)
    if (problem === null) setDraft(null)
  }
  const show = () => {
    setAsked(true)
    setOpen(true)
    setActive(-1)
  }
  const pick = (id: string) => {
    setOpen(false)
    setDraft(id)
    void save(id)
  }
  const move = (step: number) => {
    if (!listed) show()
    if (shown.length === 0) return
    setActive((at) => {
      const from = listed ? at : -1
      return from === -1 && step < 0 ? shown.length - 1 : (from + step + shown.length) % shown.length
    })
  }

  let hint = 'Click to see the models, or type to search.'
  if (!possible) hint = status.name === 'claude_api' ? 'Chosen for you. Other models show here once a key is saved.' : 'The models show here once a key is saved.'
  else if (query.isFetching) hint = 'Loading the models…'
  // Before the list is opened, a failure came from the check of a new key, which says it itself.
  else if (failed && asked) hint = `No list of models: ${failed} You can type the model's name instead.`
  else if (query.data && !failed && models.length === 0) hint = status.is_local ? 'No models are downloaded there yet.' : 'The service listed no models. Type the name instead.'
  else if (saved && saved.name !== saved.id) hint = `${saved.name}. ${hint}`

  return (
    <Field label="Model" hint={<span role="status">{hint}</span>}>
      {(id, describedBy) => (
        <>
          <span className={cx(combobox.wrapper, styles.model)}>
            <input
              id={id}
              className={controls.input}
              role="combobox"
              aria-expanded={listed}
              aria-controls={listed ? listId : undefined}
              aria-autocomplete="list"
              aria-activedescendant={current ? `${listId}-${String(active)}` : undefined}
              aria-describedby={cx(describedBy, error && `${id}-error`) || undefined}
              aria-invalid={error ? true : undefined}
              value={draft ?? status.model}
              placeholder={possible ? 'Choose a model' : undefined}
              maxLength={300}
              spellCheck={false}
              autoComplete="off"
              onClick={() => {
                show()
                // What was wrong may be put right by now, such as a server that was not started.
                if (failed && !query.isFetching) void query.refetch()
              }}
              onChange={(e) => {
                setDraft(e.target.value)
                setRefused(null)
                show()
              }}
              onBlur={() => {
                setOpen(false)
                // A refused name is sent again on Enter only, so that nothing moves under a click elsewhere.
                if (draft !== null && !error) void save(draft)
              }}
              onKeyDown={(e) => {
                if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                  e.preventDefault()
                  move(e.key === 'ArrowDown' ? 1 : -1)
                } else if (e.key === 'Enter') {
                  e.preventDefault()
                  if (current) pick(current.id)
                  else {
                    setOpen(false)
                    if (draft !== null) void save(draft)
                  }
                } else if (e.key === 'Escape' && listed) {
                  e.preventDefault()
                  e.stopPropagation()
                  setOpen(false)
                }
              }}
            />
            <span className={styles.modelArrow} aria-hidden="true">
              <Icon name="chevron" />
            </span>
            {listed && (
              // The field keeps the focus, so leaving it does not save what was typed before the pick.
              <div className={cx(combobox.panel, styles.modelPanel)} onMouseDown={(e) => e.preventDefault()}>
                <ul id={listId} role="listbox" aria-label="Models" className={combobox.list}>
                  {shown.map((m, i) => (
                    <li
                      key={m.id}
                      id={`${listId}-${String(i)}`}
                      role="option"
                      aria-selected={m.id === status.model}
                      ref={i === active ? scrollIntoView : undefined}
                      className={cx(combobox.option, i === active && combobox.active)}
                      onClick={() => pick(m.id)}
                    >
                      {m.name}
                      {m.recommended && <span className={styles.recommended}> Recommended</span>}
                      {m.name !== m.id && <span className={combobox.from}> {m.id}</span>}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </span>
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

function scrollIntoView(option: HTMLLIElement | null) {
  option?.scrollIntoView({ block: 'nearest' })
}

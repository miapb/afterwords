import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { keys, removeEngineKey, storeEngine, type KeyEngineName } from '../../api/queries'
import type { EngineStatus } from '../../api/types'
import { keyStore } from '../../lib/system'
import { KeyField } from './KeyField'

interface Props {
  status: EngineStatus
  name: KeyEngineName
  announce: (text: string, failed?: boolean, quiet?: boolean) => void
  onSave: (key: string) => Promise<unknown>
  onRemoved: () => void
}

/** The key of a summary engine. */
export function EngineKeyField({ status, name, announce, onSave, onRemoved }: Props) {
  const queryClient = useQueryClient()
  const needsAddress = name === 'openai' && !status.base_url
  const fromEnv = status.key_from_env === true
  const saved = status.needs_choice
    ? 'Found a key in ANTHROPIC_API_KEY. New meetings use it once you choose this engine.'
    : fromEnv
      ? 'Uses the key in ANTHROPIC_API_KEY.'
      : 'A key is saved.'
  const hint = needsAddress
    ? 'Choose the service first: the key belongs to its address.'
    : name === 'openai' && status.host
      ? status.is_local
        ? `Kept in ${keyStore()} and sent only to ${status.host}. A server on this PC often needs no key.`
        : `Kept in ${keyStore()} and sent only to ${status.host}.`
      : name === 'claude_api'
        ? `Kept in ${keyStore()} and sent only to api.anthropic.com. Use a key made for this app alone, with a monthly spend limit, and delete it in the Claude Console when you stop using the app.`
        : `Kept in ${keyStore()} and used only for this engine.`
  const save = (key: string) =>
    onSave(key).catch((e: unknown) => {
      // The service uses another address than the window shows.
      if (e instanceof ApiError && e.status === 409) void queryClient.invalidateQueries({ queryKey: keys.engines })
      throw e
    })
  return (
    <KeyField
      saved={status.key_set === true ? saved : null}
      elsewhere={fromEnv}
      hint={hint}
      disabled={needsAddress}
      removeText="Summaries with this engine stop working until a new key is saved."
      announce={announce}
      onSave={save}
      onRemove={async () => {
        storeEngine(queryClient, await removeEngineKey(name))
        onRemoved()
      }}
    />
  )
}

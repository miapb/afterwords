import type { EngineName, EngineStatus, SentTo } from '../api/types'

/** The one that needs no account and no other program first; Ollama, a separate install, last. */
export const ENGINE_ORDER: readonly EngineName[] = ['local', 'claude_api', 'openai', 'ollama']

/** For setting an engine up: what this PC or this app can't have comes last, and says why. */
export function setupOrder(list: readonly EngineStatus[] | undefined): readonly EngineName[] {
  const possible = (name: EngineName) => findEngine(list, name)?.included !== false
  return [...ENGINE_ORDER.filter(possible), ...ENGINE_ORDER.filter((name) => !possible(name))]
}

/** For choosing an engine for a meeting: only what can be set up here, and the one that is chosen already. */
export function choosable(list: readonly EngineStatus[] | undefined, chosen: EngineName): readonly EngineName[] {
  if (!list) return ENGINE_ORDER
  // An app without the program for the model on this PC leaves it out of the list.
  const offered = (name: EngineName) => findEngine(list, name)?.included !== false && (name !== 'local' || findEngine(list, name) != null)
  return ENGINE_ORDER.filter((name) => name === chosen || offered(name))
}

/** Names to show only while the service's list is loading; never used to say where text goes. */
const FALLBACK_NAMES: Record<EngineName, string> = {
  ollama: 'Ollama on this PC',
  claude_api: 'Claude (API key)',
  openai: 'OpenAI-compatible service',
  local: 'On this PC',
}

export function findEngine(list: readonly EngineStatus[] | undefined, name: string): EngineStatus | undefined {
  return list?.find((e) => e.name === name)
}

export function engineName(name: EngineName, status: EngineStatus | undefined): string {
  const shown = status?.display_name?.trim()
  if (shown) return shown
  return FALLBACK_NAMES[name]
}

/** The engine's name where one is chosen: before a service is picked, its general name says little. */
export function choiceName(name: EngineName, status: EngineStatus | undefined): string {
  return name === 'openai' && status && !status.base_url ? 'OpenAI or another service' : engineName(name, status)
}

/**
 * The general engine's own name as typed, for its field. The list gives the name to show, which falls
 * back to the host name or a generic name when none was typed.
 */
export function ownDisplayName(status: EngineStatus): string {
  const shown = status.display_name?.trim() ?? ''
  return shown === status.host || shown === FALLBACK_NAMES.openai ? '' : shown
}

export interface Written {
  engine: string
  engine_display_name?: string | null
  destination?: string | null
}

/**
 * Who wrote a summary or comparison: the name and destination stored when it was written, so it stays
 * true after the engine's address changes. Older versions have none, so the engine as it is now is used.
 */
export function writerName(written: Written, list: readonly EngineStatus[] | undefined): string {
  const stored = written.engine_display_name?.trim()
  if (stored) return onThisPc(written.engine, stored, written.destination?.startsWith('this PC') ?? false)
  const known = ENGINE_ORDER.find((name) => name === written.engine)
  if (!known) return written.engine
  const status = findEngine(list, known)
  return onThisPc(known, engineName(known, status), status?.is_local ?? false)
}

function onThisPc(engine: string, name: string, local: boolean): string {
  return engine === 'openai' && local && !name.includes('this PC') ? `${name} on this PC` : name
}

/** Said wherever the text's destination would be, when the engine list could not be loaded. */
export const WHERE_UNCHECKED = 'Where the text goes could not be checked.'

/** The engine list failed and there is nothing from before to go on (not merely still loading). */
export function whereUnchecked(engines: { data?: unknown; isError: boolean }): boolean {
  return engines.isError && engines.data === undefined
}

/** Where the text goes, short: "Stays on this PC" or "Sent to <host or service>". */
export function whereText(status: EngineStatus): string {
  return status.is_local ? 'Stays on this PC' : `Sent to ${status.host ?? status.destination ?? 'the cloud'}`
}

/** While recording: nothing is sent before Stop, and then only text. */
export function whereTextAfterStop(status: EngineStatus): string {
  return `After Stop, the text goes to ${status.host ?? status.destination ?? 'the cloud'}`
}

/** While a job waits or runs: the text may not have left yet. */
export function whereTextGoes(status: EngineStatus): string {
  return `The text goes to ${status.host ?? status.destination ?? 'the cloud'}`
}

/** For notes without a recording, which are sent when somebody combines them. */
export function whereTextCombined(status: EngineStatus): string {
  return `When combined, the text goes to ${status.host ?? status.destination ?? 'the cloud'}`
}

/** What has been sent, short; the names are in sentToTitle. */
export function sentToText(sent: readonly SentTo[]): string {
  return sent.length === 1 && sent[0] ? `Sent to ${sent[0].host}` : `Sent to ${sent.length} services`
}

export function sentToTitle(sent: readonly SentTo[]): string {
  // An older service does not say which: it only ever sent text.
  const text = sent.filter((s) => (s.text as boolean | undefined) !== false)
  const sound = sent.filter((s) => s.sound)
  return [
    text.length > 0 && `Text of this meeting was sent to ${listed(text)}.`,
    sound.length > 0 ? `Sound of this meeting was sent to ${listed(sound)}, to be turned into text.` : 'No sound was sent.',
  ]
    .filter(Boolean)
    .join(' ')
}

function listed(sent: readonly SentTo[]): string {
  const names = sent.map((s) => s.destination)
  return names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1) ?? ''}` : (names[0] ?? '')
}

export function destinationName(status: EngineStatus): string {
  return status.destination ?? status.host ?? 'the cloud'
}

/** The sentence for a summary run; null when nothing leaves this PC. */
export function cloudNotice(status: EngineStatus): string | null {
  return status.is_local ? null : `The transcript and your notes are sent to ${destinationName(status)} to write the summary.`
}

/** Readiness in words: "Ready." or the missing thing the service names. */
export function readyText(status: EngineStatus): string {
  return status.usable ? 'Ready.' : (status.reason ?? 'Not ready.')
}

/**
 * Where the engine sends text now, in the form the service fixes on a job (scheme://host:port).
 * Null when it cannot be told from the list, as for Ollama's address.
 */
export function destinationKey(status: EngineStatus): string | null {
  if (status.name === 'claude_api') return status.host ? `https://${status.host}:443` : null
  if (status.name === 'openai' && status.base_url) {
    try {
      const url = new URL(status.base_url)
      const port = url.port || (url.protocol === 'https:' ? '443' : '80')
      return `${url.protocol}//${url.hostname}:${port}`
    } catch {
      return null
    }
  }
  return null
}

/** A retry goes where the engine points now; set when that is not where the failed try went. */
export function movedDestination(jobDestination: string | null | undefined, status: EngineStatus | undefined): EngineStatus | null {
  if (!jobDestination || !status) return null
  const now = destinationKey(status)
  return now != null && now !== jobDestination ? status : null
}

/** The retry button's text when the destination moved. */
export function retryLabel(status: EngineStatus): string {
  return status.is_local ? 'Retry on this PC' : `Retry with ${status.host ?? destinationName(status)}`
}

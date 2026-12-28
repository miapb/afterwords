/**
 * The hosts a person has agreed to send meeting text to, from a comparison or a question; host names
 * only. The key keeps its first name, so hosts accepted before questions existed still count.
 */
export const CLOUD_HOSTS_KEY = 'meetingnotes.compareCloudHosts'
// The old single flag was given for Claude alone, so it no longer counts for any host.
const OLD_COMPARE_CLOUD_KEY = 'meetingnotes.compareCloudAcknowledged'

export function storedHosts(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(CLOUD_HOSTS_KEY) ?? '[]')
    return Array.isArray(value) ? value.filter((h): h is string => typeof h === 'string') : []
  } catch {
    return []
  }
}

/** Adds the host to the accepted ones; returns them all. */
export function acceptHost(host: string): string[] {
  const hosts = [...storedHosts().filter((h) => h !== host), host]
  try {
    localStorage.setItem(CLOUD_HOSTS_KEY, JSON.stringify(hosts))
    localStorage.removeItem(OLD_COMPARE_CLOUD_KEY)
  } catch {
    // Kept for this session only.
  }
  return hosts
}

/**
 * Whether to ask before text goes to this host. Agreed to once, it holds for all meetings. A meeting this
 * engine has only read on this PC is asked about on its own.
 */
export function mustAsk(host: string | null, engine: string, accepted: readonly string[], keptEngines: readonly string[] = []): boolean {
  return host == null || !accepted.includes(host) || keptEngines.includes(engine)
}

/** Said before the notice for such a meeting. Only what is known: a request that failed leaves no trace. */
export const KEPT_UNTIL_NOW = 'So far, every summary and answer for this meeting was made on this PC.'

// An engine without a host is keyed by its name.
export const hostKey = (info: { host?: string | null; engine: string }) => info.host ?? info.engine

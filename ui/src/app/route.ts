import { SETTINGS_SECTION_IDS } from '../features/settings/settingsSections'
import type { HitTab } from '../lib/search'
import { isPhone } from '../lib/system'

export interface MeetingsRoute {
  view: 'meetings'
  meetingId: number | null
  /** The search box's text; empty when not searching. */
  q: string
  /**
   * Set when a search hit opened the meeting: the part to show, and the transcript line or added note.
   * The comparison and ask views are tabs too; their line is the transcript line opened from them.
   */
  focus: { tab: HitTab; line: number | null } | null
  /** On a phone: the list of meetings, which is a page of its own there. */
  list?: true
}

export type Route =
  | MeetingsRoute
  /** `menu`, on a phone: the list of the sections. */
  | { view: 'settings'; section: string; menu?: true }
  | { view: 'action-items' }
  | { view: 'decisions'; seriesId: number | null }
  | { view: 'standups' }

/** Settings show one section at a time; without one in the address it is the first. */
export function settingsRoute(section?: string): Route {
  return { view: 'settings', section: SETTINGS_SECTION_IDS.find((id) => id === section) ?? SETTINGS_SECTION_IDS[0] ?? '' }
}

const TABS: readonly HitTab[] = ['summary', 'transcript', 'notes', 'others', 'combined', 'comparison', 'ask', 'decisions']
const WITH_LINE: readonly HitTab[] = ['transcript', 'others', 'comparison', 'ask']

export function meetingsRoute(meetingId: number | null, q = '', focus: MeetingsRoute['focus'] = null): MeetingsRoute {
  return { view: 'meetings', meetingId, q, focus }
}

const SETTINGS_MENU: Route = { view: 'settings', section: '', menu: true }

/** The meetings, found by the words of the search if there are any. */
export const listRoute = (q = ''): MeetingsRoute => ({ ...meetingsRoute(null, q), list: true })

export function parseRoute(hash: string): Route {
  const [path = '', search = ''] = hash.replace(/^#\/?/, '').split('?', 2)
  if (path === 'settings' && isPhone()) return { ...SETTINGS_MENU }
  if (path === 'settings' || path.startsWith('settings/')) return settingsRoute(path.slice('settings/'.length))
  if (path === 'action-items') return { view: 'action-items' }
  if (path === 'standups') return { view: 'standups' }
  const log = /^decisions(?:\/(\d+))?$/.exec(path)
  if (log) return { view: 'decisions', seriesId: log[1] ? Number(log[1]) : null }
  const match = /^meetings\/(\d+)$/.exec(path)
  const meetingId = match ? Number(match[1]) : null
  const params = new URLSearchParams(search)
  if (path === 'meetings' && isPhone()) return listRoute(params.get('q') ?? '')
  const tab = TABS.find((t) => t === params.get('tab'))
  const line = Number(params.get('line'))
  const focus = meetingId != null && tab ? { tab, line: WITH_LINE.includes(tab) && Number.isSafeInteger(line) && line > 0 ? line : null } : null
  return meetingsRoute(meetingId, params.get('q') ?? '', focus)
}

export function routeHash(route: Route): string {
  if (route.view === 'settings' && isPhone()) return route.menu ? '#/settings' : `#/settings/${route.section}`
  if (route.view === 'settings') return route.section === SETTINGS_SECTION_IDS[0] ? '#/settings' : `#/settings/${route.section}`
  if (route.view === 'action-items') return '#/action-items'
  if (route.view === 'standups') return '#/standups'
  if (route.view === 'decisions') return route.seriesId == null ? '#/decisions' : `#/decisions/${route.seriesId}`
  const params = new URLSearchParams()
  if (route.q) params.set('q', route.q)
  if (route.focus && route.meetingId != null) {
    params.set('tab', route.focus.tab)
    if (route.focus.line != null) params.set('line', String(route.focus.line))
  }
  const search = params.size > 0 ? `?${params.toString()}` : ''
  return (route.list ? '#/meetings' : route.meetingId == null ? '#/' : `#/meetings/${route.meetingId}`) + search
}

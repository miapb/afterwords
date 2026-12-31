import { useSyncExternalStore } from 'react'
import { parseRoute, type Route } from '../app/route'
import { Icon } from '../components/Icon'
import { cx } from '../lib/cx'
import styles from './PhoneBack.module.css'

/** The page above this one; null where the bar at the bottom is the way on. */
function above(route: Route): { href: string; words: string } | null {
  if (route.view === 'settings') return route.menu ? null : { href: '#/settings', words: 'Settings' }
  if (route.view === 'standups') return { href: '#/meetings', words: 'Meetings' }
  if (route.view !== 'meetings' || route.meetingId == null) return null
  return { href: `#/meetings${route.q ? `?${new URLSearchParams({ q: route.q }).toString()}` : ''}`, words: route.q ? 'Search' : 'Meetings' }
}

const subscribe = (onChange: () => void) => {
  window.addEventListener('hashchange', onChange)
  return () => window.removeEventListener('hashchange', onChange)
}

export function PhoneBack() {
  const up = above(parseRoute(useSyncExternalStore(subscribe, () => window.location.hash)))
  if (!up) return null
  return (
    <a className={cx(styles.back, 'press')} href={up.href}>
      <Icon name="previous" size={22} />
      {up.words}
    </a>
  )
}

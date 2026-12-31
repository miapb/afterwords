import type { ReactNode } from 'react'
import { Icon } from '../components/Icon'
import { cx } from '../lib/cx'
import styles from './PhoneTabs.module.css'

export type Tab = 'home' | 'meetings' | 'action-items' | 'decisions'

interface Props {
  /** The part of the app that is open; null in Settings. */
  current: Tab | null
  /** Starts a recording or says why that cannot be; null while one starts. */
  onRecord: (() => void) | null
  /** The meeting being recorded: the button then leads to it. */
  recordingId: number | null
}

/** The parts of the app at the bottom of a phone, with the button that records in the middle. */
export function PhoneTabs({ current, onRecord, recordingId }: Props) {
  const link = (tab: Tab, href: string, icon: ReactNode, words: string) => (
    <a className={cx(styles.tab, current === tab && styles.on)} href={href} aria-current={current === tab ? 'page' : undefined}>
      {icon}
      {words}
    </a>
  )
  return (
    <nav className={styles.tabs} aria-label="Parts of the app">
      {link('home', '#/', <Icon name="home" size={24} />, 'Home')}
      {link('meetings', '#/meetings', <Icon name="list" size={24} />, 'Meetings')}
      {recordingId != null ? (
        <a className={cx(styles.record, 'press')} href={`#/meetings/${String(recordingId)}`} aria-label="Show the recording">
          <span className={cx(styles.dot, styles.runs)} />
        </a>
      ) : (
        <button type="button" className={cx(styles.record, 'press')} aria-label="New recording" disabled={!onRecord} onClick={() => onRecord?.()}>
          <span className={styles.dot} />
        </button>
      )}
      {link('action-items', '#/action-items', <Icon name="tasks" size={24} />, 'Action items')}
      {link('decisions', '#/decisions', <Icon name="flag" size={24} />, 'Decisions')}
    </nav>
  )
}

/** Search and settings, at the top right of the pages that have nothing else there. */
export function PhoneTools({ onSearch }: { onSearch: () => void }) {
  return (
    <div className={styles.tools}>
      <button type="button" className={cx(styles.tool, 'press')} aria-label="Search" onClick={onSearch}>
        <Icon name="search" size={23} />
      </button>
      <a className={cx(styles.tool, 'press')} href="#/settings" aria-label="Settings">
        <Icon name="settings" size={23} />
      </a>
    </div>
  )
}

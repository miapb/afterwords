import type { LastRestore, RestoreItem, RestoreRunning } from '../api/types'
import { formatSize } from './backup'
import { formatDateTime } from './format'

const KIND: Record<RestoreItem['kind'], string> = {
  full: 'Backup',
  daily: 'Daily copy',
  upgrade: 'Copy from before an upgrade',
  retention: 'Copy from before old meetings were deleted',
  before_test: 'Copy from before the first test version',
  set_aside: 'Your data from before a restore',
}

export const whenText = (time: string, locale?: string) => formatDateTime(new Date(time), locale)

/** What an item is and what comes back with it. */
export function itemText(item: RestoreItem, locale?: string): string {
  const parts = [KIND[item.kind], formatSize(item.bytes)]
  if (!item.problem) parts.push(item.contents === 'everything' ? 'meetings, settings and audio' : 'meetings, no audio')
  if (item.expires_at) parts.push(`deleted ${whenText(item.expires_at, locale)}`)
  return parts.join(' · ')
}

export function confirmText(item: RestoreItem): string {
  return item.contents === 'everything'
    ? 'Your meetings, settings and audio go back to how they were then. Anything you added or changed later is no longer in the app.'
    : 'Your meetings go back to how they were then. Anything you added or changed in them later is no longer in the app. Your settings stay.'
}

export function restoringText(running: RestoreRunning): string {
  if (running.phase === 'ready') return 'Starting AfterWords with the restored data…'
  if (running.phase === 'checking') return 'Checking the database…'
  return running.bytes_total > 0
    ? `Copying and checking: ${formatSize(running.bytes_done)} of ${formatSize(running.bytes_total)}`
    : 'Checking the database…'
}

export function lastRestoreText(last: LastRestore, locale?: string): string {
  const when = whenText(last.restored_at, locale)
  if (!last.kind || !last.created_at) return `${when}: started without meetings.`
  return `${when}: went back to ${whenText(last.created_at, locale)}.`
}

import { useId, useLayoutEffect, useRef, useState } from 'react'
import type { Tag } from '../../api/types'
import { Icon } from '../../components/Icon'
import { ResizeHandle } from '../../components/ResizeHandle'
import { cx } from '../../lib/cx'
import { tagColor } from '../../lib/tagColor'
import { readTagsHeight, settleTags, TAGS_AUTO, TAGS_MIN, tagsMax, writeTagsHeight } from '../../lib/tagsHeight'
import styles from './Sidebar.module.css'
import { SIDE_TAGS_ID } from './sidebarToggle'

const SHOWN = 4
const FOLDED_KEY = 'meetingnotes.tagsFolded'

function readFolded() {
  try {
    return localStorage.getItem(FOLDED_KEY) === '1'
  } catch {
    return false
  }
}

function storage(): Storage | undefined {
  try {
    return window.localStorage
  } catch {
    return undefined
  }
}

interface Props {
  tags: Tag[]
  /** Meetings per tag id in the list as it is without a tag filter. */
  counts: Map<number, number>
  activeId: number | null
  onPick: (tagId: number | null) => void
  /** Search results stand over the tags instead of the meetings. They need the room, so the tags are folded. */
  searching: boolean
}

/**
 * The tags in use, most used first. A click shows only that tag's meetings; a second click shows all again.
 * The line above them can be dragged, which gives the tags or the meeting list more room.
 */
export function SideTags({ tags, counts, activeId, onPick, searching }: Props) {
  const [all, setAll] = useState(false)
  const [foldedAlways, setFoldedAlways] = useState(readFolded)
  // Opened during a search; that lasts until the search is over. A height they are dragged to is kept.
  const [openInSearch, setOpenInSearch] = useState(false)
  if (!searching && openInSearch) setOpenInSearch(false)
  const folded = searching ? !openInSearch : foldedAlways
  const [chosenHeight, setChosenHeight] = useState(() => readTagsHeight(storage()))
  const [dragHeight, setDragHeight] = useState<number | null>(null)
  const section = useRef<HTMLElement>(null)
  const [room, setRoom] = useState({ value: TAGS_MIN, max: TAGS_MIN })
  const headingId = useId()
  const count = (tag: Tag) => counts.get(tag.id) ?? 0
  const used = tags
    .filter((t) => count(t) > 0 || t.id === activeId)
    .sort((a, b) => count(b) - count(a) || a.name.localeCompare(b.name))
  const any = used.length > 0

  // What the divider tells and allows follows the heights on screen, whatever changed them.
  useLayoutEffect(() => {
    const own = section.current
    const list = own?.parentElement?.querySelector<HTMLElement>('[data-side-list]')
    if (!own || !list) return
    const measure = () => {
      const value = Math.round(own.offsetHeight)
      const max = tagsMax(value, list.offsetHeight)
      setRoom((now) => (now.value === value && now.max === max ? now : { value, max }))
    }
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(own)
    observer.observe(list)
    return () => observer.disconnect()
  }, [any, searching])

  if (!any) return null
  const fold = (next: boolean) => {
    if (searching) {
      setOpenInSearch(!next)
      return
    }
    try {
      localStorage.setItem(FOLDED_KEY, next ? '1' : '0')
    } catch {
      // Folded until the app closes.
    }
    setFoldedAlways(next)
  }
  const commit = (next: number) => {
    if (next === TAGS_AUTO) {
      fold(false)
      setAll(false)
    } else {
      const end = settleTags(next)
      // Folded tags with a filter on are taller than their heading; a key that makes them smaller keeps them folded.
      if (end.folded || (folded && dragHeight == null && next <= room.value)) {
        fold(true)
        return
      }
      fold(false)
      next = end.height
    }
    setChosenHeight(next)
    writeTagsHeight(storage(), next)
  }
  const height = dragHeight ?? (folded || chosenHeight === TAGS_AUTO ? null : chosenHeight)
  // While dragging, the tags show as soon as there is room for them.
  const closed = dragHeight != null ? settleTags(dragHeight).folded : folded
  const sized = height != null
  const top = used.slice(0, SHOWN)
  const active = used.find((t) => t.id === activeId)
  // Folded, the tag the list is filtered on still shows, so the filter can be seen and taken off.
  const shown = closed ? (active ? [active] : []) : all || sized ? used : active && !top.includes(active) ? [...top, active] : top

  return (
    <>
      <div className={cx(styles.rule, styles.split)}>
        <ResizeHandle
          label="Resize tags"
          growsTo="up"
          value={room.value}
          min={TAGS_MIN}
          max={room.max}
          initial={TAGS_AUTO}
          onPreview={setDragHeight}
          onCommit={commit}
          onStop={() => setDragHeight(null)}
        />
      </div>
      <section
        ref={section}
        className={cx(styles.tags, !closed && styles.tagsOpen, sized && styles.tagsSized)}
        style={sized ? { height } : undefined}
        aria-labelledby={headingId}
      >
        <h2 id={headingId} className={cx(styles.listTitle, styles.tagsTitle)}>
          <button
            id={SIDE_TAGS_ID}
            type="button"
            className={styles.tagsFold}
            aria-expanded={!closed}
            onClick={() => fold(!folded)}
          >
            Tags
            <Icon name="chevron" size={12} />
          </button>
        </h2>
        <div className={styles.tagRows}>
          {shown.map((tag) => (
            <button
              key={tag.id}
              type="button"
              className={cx(styles.tagRow, tag.id === activeId && styles.tagRowOn, 'press')}
              aria-pressed={tag.id === activeId}
              onClick={() => onPick(tag.id === activeId ? null : tag.id)}
            >
              <span className={styles.tagName}>
                <span className={styles.tagDot} style={{ background: tagColor(tag) }} aria-hidden="true" />
                <span className={styles.tagText}>{tag.name}</span>
              </span>{' '}
              <span className={styles.navCount}>
                {count(tag)} <span className="visually-hidden">{count(tag) === 1 ? 'meeting' : 'meetings'}</span>
              </span>
            </button>
          ))}
        </div>
        {!closed && !sized && (used.length > shown.length || all) ? (
          <button type="button" className={cx(styles.tagsMore, 'press')} aria-expanded={all} onClick={() => setAll(!all)}>
            {all ? 'Show fewer' : `Show all ${used.length}`}
          </button>
        ) : null}
      </section>
    </>
  )
}

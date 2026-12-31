import { useEffect, useRef, useState, type KeyboardEvent, type RefObject } from 'react'
import type { Tag } from '../../api/types'
import { Icon } from '../../components/Icon'
import { cx } from '../../lib/cx'
import { isPhone } from '../../lib/system'
import { MAX_QUERY_CHARS, SEARCH_DEBOUNCE_MS } from '../../lib/search'
import { focusFirstResult, SEARCH_INPUT_ID } from './searchFocus'
import styles from './SearchBox.module.css'

const MAX_SUGGESTIONS = 3

interface Props {
  /** The query in the route. */
  query: string
  onSearch: (query: string) => void
  tags: readonly Tag[]
  activeTagId: number | null
  /** What narrows the search, such as a tag; null when all meetings are searched. */
  filter: string | null
  onPickTag: (tagId: number) => void
  /** In the side menu, or at the top right of the page: above the transcript when that is beside it. */
  place: 'side' | 'top'
  aboveDrawer?: boolean
  /** The buttons of an open meeting are on the same row, so a filled field makes room for them when it is left. */
  overMeeting?: boolean
  /** Brings the box into view, which also puts the keyboard in it. Null while it is in view. */
  onShow?: (() => void) | null
}

function typingIn(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName))
}

function cancel(timer: RefObject<number | undefined>) {
  window.clearTimeout(timer.current)
  timer.current = undefined
}

/** Sends the query a moment after typing stops; Enter sends it at once. Tags that match are offered as a filter. */
export function SearchBox({ query, onSearch, tags, activeTagId, filter, onPickTag, place, aboveDrawer, overMeeting, onShow = null }: Props) {
  const inputRef = useRef<HTMLInputElement>(null)
  const suggestionsRef = useRef<HTMLDivElement>(null)
  const timer = useRef<number | undefined>(undefined)
  const [draft, setDraft] = useState(query)
  const [sent, setSent] = useState(query)
  const [seen, setSeen] = useState(query)
  const [dropped, setDropped] = useState(false)

  // The route's query changed, and not because of what was typed here (back, forward, a link), or a
  // pending search was dropped: show the route's query.
  if (query !== seen || dropped) {
    setSeen(query)
    setDropped(false)
    if (query !== sent || dropped) {
      setSent(query)
      setDraft(query)
    }
  }

  const send = (value: string) => {
    cancel(timer)
    const next = value.trim() ? value : ''
    setSent(next)
    onSearch(next)
  }

  useEffect(() => () => cancel(timer), [])

  // Opening a hit, Back or Forward while a search waits: drop it, or it would undo that navigation.
  useEffect(() => {
    const onRoute = () => {
      if (timer.current === undefined) return
      cancel(timer)
      setDropped(true)
    }
    window.addEventListener('hashchange', onRoute)
    return () => window.removeEventListener('hashchange', onRoute)
  }, [])

  const showRef = useRef(onShow)
  const selectWhenShown = useRef(false)
  useEffect(() => {
    showRef.current = onShow
    if (onShow || !selectWhenShown.current) return
    selectWhenShown.current = false
    inputRef.current?.select()
  })
  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      const own = event.target === inputRef.current
      const ctrlK = (event.key === 'k' || event.key === 'K') && (event.ctrlKey || event.metaKey) && !event.altKey
      const slash = event.key === '/' && !event.ctrlKey && !event.metaKey
      // Neither shortcut takes focus from another field, such as the notes editor.
      if (!(ctrlK || slash) || (typingIn(event.target) && !(ctrlK && own))) return
      event.preventDefault()
      if (showRef.current) {
        // Not behind a dialog, which keeps the keyboard.
        if (document.querySelector('dialog[open]')) return
        selectWhenShown.current = true
        showRef.current()
        return
      }
      inputRef.current?.focus()
      inputRef.current?.select()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const typed = draft.trim().toLowerCase()
  const suggestions = typed
    ? tags.filter((t) => t.id !== activeTagId && t.name.toLowerCase().includes(typed)).slice(0, MAX_SUGGESTIONS)
    : []

  const suggestionButtons = () => [...(suggestionsRef.current?.querySelectorAll<HTMLButtonElement>('button') ?? [])]

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter') {
      event.preventDefault()
      send(draft)
    } else if (event.key === 'Escape' && draft) {
      event.preventDefault()
      setDraft('')
      send('')
    } else if (event.key === 'ArrowDown') {
      const first = suggestionButtons()[0]
      if (first) {
        event.preventDefault()
        first.focus()
      } else if (focusFirstResult()) {
        event.preventDefault()
      }
    }
  }

  const onSuggestionKey = (event: KeyboardEvent) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    const items = suggestionButtons()
    const index = items.findIndex((el) => el === document.activeElement)
    event.preventDefault()
    if (event.key === 'ArrowUp') {
      ;(items[index - 1] ?? inputRef.current)?.focus()
    } else if (items[index + 1]) {
      items[index + 1]?.focus()
    } else {
      focusFirstResult()
    }
  }

  return (
    <div
      className={cx(styles.box, place === 'top' && styles.top, aboveDrawer && styles.aboveDrawer)}
      data-filled={draft && !overMeeting ? true : undefined}
      // Above the transcript the field keeps its width, and shows its words.
      data-searching={draft && overMeeting && !aboveDrawer ? true : undefined}
    >
      {/* A click anywhere in the field, also on the icon alone in a narrow window, starts typing. */}
      <div className={styles.search} role="search" onClick={() => inputRef.current?.focus()}>
        <Icon name="search" size={16} />
        <label htmlFor={SEARCH_INPUT_ID} className="visually-hidden">
          Search meetings
        </label>
        <input
          ref={inputRef}
          id={SEARCH_INPUT_ID}
          type="search"
          className={styles.searchInput}
          placeholder={filter ? `Search ${filter}` : 'Search all meetings'}
          autoComplete="off"
          spellCheck={false}
          maxLength={MAX_QUERY_CHARS}
          aria-keyshortcuts="Control+K /"
          value={draft}
          onChange={(e) => {
            const value = e.target.value
            setDraft(value)
            cancel(timer)
            timer.current = window.setTimeout(() => send(value), SEARCH_DEBOUNCE_MS)
          }}
          onKeyDown={onKeyDown}
        />
        {!draft && !isPhone() && (
          <kbd className={styles.keys} aria-hidden="true">
            Ctrl K
          </kbd>
        )}
      </div>
      {suggestions.length > 0 && (
        <div ref={suggestionsRef} className={styles.suggestions} role="group" aria-label="Matching tags" onKeyDown={onSuggestionKey}>
          {suggestions.map((tag) => (
            <button
              key={tag.id}
              type="button"
              className={cx(styles.suggestion, 'press')}
              aria-label={`Filter by the tag ${tag.name}`}
              onClick={() => {
                onPickTag(tag.id)
                setDraft('')
                send('')
                inputRef.current?.focus()
              }}
            >
              <span className={styles.suggestionKind}>Tag</span>
              <span>{tag.name}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

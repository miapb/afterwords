import type { KeyboardEvent } from 'react'

/** Arrow keys, Home and End move between the items; true when the key did. */
export function moveInMenu(event: KeyboardEvent, list: HTMLElement | null): boolean {
  const entries = [...(list?.querySelectorAll<HTMLElement>('[role^="menuitem"]') ?? [])]
  const index = entries.findIndex((el) => el === document.activeElement)
  const next =
    event.key === 'ArrowDown' ? (index + 1) % entries.length
    : event.key === 'ArrowUp' ? (index - 1 + entries.length) % entries.length
    : event.key === 'Home' ? 0
    : event.key === 'End' ? entries.length - 1
    : null
  if (next == null) return false
  event.preventDefault()
  entries[next]?.focus()
  return true
}

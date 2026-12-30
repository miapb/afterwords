import { useEffect, useLayoutEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import { errorText } from '../../api/errors'
import { useUpdateMeeting } from '../../api/queries'
import type { Job, Meeting } from '../../api/types'
import floating from '../../components/Floating.module.css'
import { MenuItems, type MenuItem } from '../../components/Menu'
import { useOutsideClose } from '../../components/useOutsideClose'
import { cx } from '../../lib/cx'
import { moveInMenu } from '../../lib/moveInMenu'
import { meetingState, whyNotDeleted } from '../../lib/status'
import bar from '../meeting/MeetingTopBar.module.css'
import styles from './MeetingMenu.module.css'

export interface MenuPlace {
  x: number
  y: number
}

interface Props extends MenuPlace {
  meeting: Meeting
  liveJob: Job | undefined
  /** A question about it is being answered. */
  answering: boolean
  onOpen: () => void
  onDelete: () => void
  /** Focus goes to its row, to the one after it when it leaves the list, or stays where it went. */
  onClose: (focus: 'row' | 'next' | null) => void
}

/** What a right click on a meeting in the side menu offers; Shift+F10 and the menu key open it too. */
export function MeetingMenu({ meeting, x, y, liveJob, answering, onOpen, onDelete, onClose }: Props) {
  const root = useRef<HTMLDivElement>(null)
  const update = useUpdateMeeting(meeting.id)
  const blocked = whyNotDeleted(meetingState(meeting, liveJob), answering)
  // Until the archive has answered, so that a no is seen.
  const close = () => {
    if (!update.isPending) onClose(null)
  }
  useOutsideClose(true, root, close)

  // Kept inside the window.
  useLayoutEffect(() => {
    const el = root.current
    if (!el) return
    el.style.left = `${String(Math.max(8, Math.min(x, window.innerWidth - el.offsetWidth - 8)))}px`
    el.style.top = `${String(Math.max(8, Math.min(y, window.innerHeight - el.offsetHeight - 8)))}px`
  }, [x, y])
  useEffect(() => {
    root.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus()
  }, [])

  const items: MenuItem[] = [
    { key: 'open', label: 'Open', onSelect: onOpen },
    {
      key: 'archive',
      label: meeting.archived ? 'Unarchive' : 'Archive',
      staysOpen: true,
      onSelect: () => update.mutate({ archived: !meeting.archived }, { onSuccess: () => onClose('next') }),
    },
    {
      key: 'delete',
      label: 'Delete',
      danger: true,
      staysOpen: true,
      disabled: blocked != null,
      hint: blocked ?? undefined,
      // Without a question: the message that it is deleted offers Undo, and takes the focus.
      onSelect: () => {
        onClose(null)
        onDelete()
      },
    },
  ]

  return createPortal(
    <div
      ref={root}
      className={cx(floating.surface, styles.menu)}
      role="menu"
      aria-label={meeting.title}
      onKeyDown={(event) => {
        if (event.key === 'Escape' || event.key === 'Tab') {
          event.preventDefault()
          event.stopPropagation()
          onClose('row')
        } else moveInMenu(event, root.current)
      }}
      // A click on its text keeps the keyboard in it.
      tabIndex={-1}
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) close()
      }}
      onContextMenu={(event) => event.preventDefault()}
    >
      <MenuItems
        items={items}
        onPick={(item) => {
          if (!item.staysOpen) onClose('row')
          item.onSelect()
        }}
      />
      {update.error && (
        <p className={bar.confirmText} role="alert">
          Not saved: {errorText(update.error)}
        </p>
      )}
    </div>,
    document.body,
  )
}

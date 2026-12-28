import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { errorText } from '../../api/errors'
import { useUpdateMeeting } from '../../api/queries'
import type { Job, Meeting } from '../../api/types'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { MenuItems, type MenuItem } from '../../components/Menu'
import { useOutsideClose } from '../../components/useOutsideClose'
import { cx } from '../../lib/cx'
import { moveInMenu } from '../../lib/moveInMenu'
import { meetingState } from '../../lib/status'
import bar from '../meeting/MeetingTopBar.module.css'
import styles from './MeetingMenu.module.css'

export interface MenuPlace {
  meeting: Meeting
  x: number
  y: number
}

interface Props extends MenuPlace {
  liveJob: Job | undefined
  onOpen: () => void
  onDelete: () => void
  onClose: (returnFocus: boolean) => void
}

/** What a right click on a meeting in the side menu offers; Shift+F10 and the menu key open it too. */
export function MeetingMenu({ meeting, x, y, liveJob, onOpen, onDelete, onClose }: Props) {
  const root = useRef<HTMLDivElement>(null)
  const [asking, setAsking] = useState(false)
  const update = useUpdateMeeting(meeting.id)
  const state = meetingState(meeting, liveJob)
  const blocked =
    state.kind === 'recording' ? 'Stop the recording first'
    : state.kind === 'processing' ? 'Wait until processing is done'
    : state.kind === 'comparing' && !state.queued ? 'Wait until the comparison is done'
    : null
  useOutsideClose(true, root, () => onClose(false))

  // Kept inside the window, also when the confirmation is larger than the menu was.
  useLayoutEffect(() => {
    const el = root.current
    if (!el) return
    el.style.left = `${String(Math.max(8, Math.min(x, window.innerWidth - el.offsetWidth - 8)))}px`
    el.style.top = `${String(Math.max(8, Math.min(y, window.innerHeight - el.offsetHeight - 8)))}px`
  }, [x, y, asking])
  useEffect(() => {
    root.current?.querySelector<HTMLElement>(asking ? '[data-autofocus]' : '[role="menuitem"]')?.focus()
  }, [asking])

  const items: MenuItem[] = [
    { key: 'open', label: 'Open', onSelect: onOpen },
    {
      key: 'archive',
      label: meeting.archived ? 'Unarchive' : 'Archive',
      staysOpen: true,
      onSelect: () => update.mutate({ archived: !meeting.archived }, { onSuccess: () => onClose(true) }),
    },
    { key: 'delete', label: 'Delete', danger: true, staysOpen: true, disabled: blocked != null, hint: blocked ?? undefined, onSelect: () => setAsking(true) },
  ]

  return createPortal(
    <div
      ref={root}
      className={cx(floating.surface, styles.menu)}
      role={asking ? 'dialog' : 'menu'}
      aria-label={asking ? 'Delete this meeting?' : meeting.title}
      onKeyDown={(event) => {
        if (event.key === 'Escape' || (event.key === 'Tab' && !asking)) {
          event.preventDefault()
          event.stopPropagation()
          onClose(true)
        } else if (!asking) moveInMenu(event, root.current)
      }}
      onContextMenu={(event) => event.preventDefault()}
    >
      {asking ? (
        <div className={bar.confirm}>
          <p className={bar.confirmTitle}>Delete “{meeting.title}”?</p>
          <p className={bar.confirmText}>
            {meeting.recorded
              ? 'Its transcript, summaries, your notes and any kept audio go too. '
              : 'Your notes, the notes from others and the combined summary go too. '}
            You can undo for a few seconds.
          </p>
          <div className={bar.confirmActions}>
            <Button size="sm" variant="ghost" data-autofocus onClick={() => onClose(true)}>
              Cancel
            </Button>
            <Button size="sm" variant="danger" onClick={() => {
              onClose(false)
              onDelete()
            }}>
              Delete
            </Button>
          </div>
        </div>
      ) : (
        <MenuItems
          items={items}
          onPick={(item) => {
            if (!item.staysOpen) onClose(false)
            item.onSelect()
          }}
        />
      )}
      {update.error && (
        <p className={bar.confirmText} role="alert">
          Not saved: {errorText(update.error)}
        </p>
      )}
    </div>,
    document.body,
  )
}

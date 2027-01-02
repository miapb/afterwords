import { useEffect, useRef } from 'react'

interface Props {
  /** The phone may not show notifications. */
  quiet: boolean
  onStart: () => void
  onCancel: () => void
}

/** Shown before every recording. */
export function Reminder({ quiet, onStart, onCancel }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    dialog.current?.showModal()
  }, [])
  return (
    <dialog ref={dialog} aria-labelledby="reminder" onCancel={onCancel}>
      <h2 id="reminder">Tell the others first</h2>
      <p>Let everyone know that you are recording, and why.</p>
      {quiet && (
        <p>
          Notifications are off, so with the screen locked you won’t hear about it when a call pauses the recording.
          You can switch them on in Settings.
        </p>
      )}
      <button className="primary" onClick={onStart}>
        Start recording
      </button>
      <button onClick={onCancel}>Not now</button>
    </dialog>
  )
}

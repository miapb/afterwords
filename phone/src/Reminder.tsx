import { useEffect, useRef } from 'react'

/** Shown before every recording. */
export function Reminder({ onStart, onCancel }: { onStart: () => void; onCancel: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    dialog.current?.showModal()
  }, [])
  return (
    <dialog ref={dialog} aria-labelledby="reminder" onCancel={onCancel}>
      <h2 id="reminder">Tell the others first</h2>
      <p>Let everyone know that you are recording, and why.</p>
      <button className="primary" onClick={onStart}>
        Start recording
      </button>
      <button onClick={onCancel}>Not now</button>
    </dialog>
  )
}

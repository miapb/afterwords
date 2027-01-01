import { isTauri } from '@tauri-apps/api/core'
import { useEffect, useEffectEvent, useState } from 'react'
import { useSettings } from '../api/queries'
import type { RecordAs } from '../api/types'
import { Button } from '../components/Button'
import { Dialog } from '../components/Dialog'
import { askForMicrophone, openPhoneSettings, type Allowed } from './recorder'

interface Props {
  how: RecordAs
  /** `told` when the person was reminded to tell the others. */
  onStart: (how: RecordAs, told: boolean) => void
  onCancel: () => void
}

/** Before a recording on a phone: may AfterWords use the microphone, and do the others know? */
export function AskFirst({ how, onStart, onCancel }: Props) {
  const reminds = useSettings().data?.remind_to_tell_others !== false
  const [allowed, setAllowed] = useState<Allowed | null>(null)
  const answered = useEffectEvent((answer: Allowed) => {
    if (answer.microphone && !reminds) onStart(how, false)
    else setAllowed(answer)
  })
  useEffect(() => {
    let gone = false
    const asked = isTauri() ? askForMicrophone() : Promise.resolve({ microphone: true, notifications: true })
    // What is wrong with the microphone is said by the start itself.
    void asked.catch(() => ({ microphone: true, notifications: true })).then((answer) => {
      if (!gone) answered(answer)
    })
    return () => {
      gone = true
    }
  }, [])

  if (allowed?.microphone === false)
    return (
      <Dialog
        open
        title="The microphone is off"
        onClose={onCancel}
        actions={
          <>
            <Button variant="ghost" onClick={onCancel}>
              Not now
            </Button>
            <Button variant="primary" onClick={() => void openPhoneSettings().finally(onCancel)}>
              Open Settings
            </Button>
          </>
        }
      >
        <p>AfterWords may not use the microphone. Switch it on in Settings, then come back.</p>
      </Dialog>
    )
  return (
    <Dialog
      open={allowed !== null}
      title="Tell the others first"
      onClose={onCancel}
      actions={
        <>
          <Button variant="ghost" onClick={onCancel}>
            Not now
          </Button>
          <Button variant="primary" onClick={() => onStart(how, true)}>
            Start recording
          </Button>
        </>
      }
    >
      <p>Let everyone know that you are recording, and why.</p>
      {allowed?.notifications === false && (
        <p>
          Notifications are off, so with the screen locked you won’t hear about it when a call pauses the recording. You can switch them on in
          Settings.
        </p>
      )}
    </Dialog>
  )
}

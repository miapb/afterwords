import { useState } from 'react'
import { Icon } from './Icon.tsx'
import { ANDROID } from './phone.ts'
import type { Status } from './recorder.ts'
import { clock, lost } from './words.ts'

interface Props {
  status: Status
  onStop: () => Promise<void>
  onResume: () => Promise<void>
}

export function RecordingNow({ status, onStop, onResume }: Props) {
  const [stopping, setStopping] = useState(false)
  const paused = status.state === 'paused'
  return (
    <main className="now">
      <p className="state" role="status">
        {paused ? 'Paused' : 'Recording'}
      </p>
      <p className="time" role="timer">
        {clock(status.duration_ms)}
      </p>
      <meter aria-label="Sound level" min={0} max={1} value={status.level} />
      {paused && (
        <div className="notice" role="alert">
          <p>
            {ANDROID
              ? 'Something else needs the microphone, such as a call, or it is switched off for all apps. The recording goes on by itself after that.'
              : 'The phone needed the microphone, for a call or an alarm for example.'}
          </p>
          <button onClick={() => void onResume()}>Go on recording</button>
        </div>
      )}
      {status.mic_silent && (
        <p className="notice" role="alert">
          No sound comes in. The microphone may be switched off.
        </p>
      )}
      {status.low_disk && (
        <p className="notice" role="alert">
          Little space is left on the phone. The recording stops and is saved when it is full.
        </p>
      )}
      {status.lost_ms > 0 && <p className="muted">{lost(status.lost_ms)}</p>}
      <p className="muted">
        {ANDROID
          ? 'You can lock the screen, use other apps or swipe AfterWords away. The recording goes on until you press Stop.'
          : // On an iPhone, swiping an app away ends it.
            'You can lock the screen or use other apps. Don’t swipe AfterWords away: that ends the recording.'}
      </p>
      <footer>
        <button
          className="record stop"
          disabled={stopping}
          onClick={() => {
            setStopping(true)
            void onStop().finally(() => setStopping(false))
          }}
        >
          <Icon name="stop" />
          Stop
        </button>
      </footer>
    </main>
  )
}

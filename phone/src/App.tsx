import { useEffect, useState } from 'react'
import { Recordings } from './Recordings.tsx'
import { RecordingNow } from './RecordingNow.tsx'
import { Reminder } from './Reminder.tsx'
import { recorder, type Recording } from './recorder.ts'
import { usePoll } from './usePoll.ts'
import { explain } from './words.ts'

export function App() {
  const [status, askStatus] = usePoll(recorder.status, 200)
  const [recordings, setRecordings] = useState<Recording[] | null>(null)
  const [reminding, setReminding] = useState(false)
  const [quiet, setQuiet] = useState(false)
  const [microphoneOff, setMicrophoneOff] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const idle = status?.state === 'idle'
  const refresh = () =>
    recorder.list().then(setRecordings, (reason: unknown) => {
      setRecordings([])
      setError(explain(reason))
    })
  // Also when a recording ended by itself, because the phone was full for example.
  useEffect(() => {
    if (idle) void refresh()
  }, [idle])

  const attempt = async (action: () => Promise<unknown>) => {
    setError(null)
    try {
      await action()
    } catch (reason) {
      if (reason === 'microphone-off') setMicrophoneOff(true)
      else setError(explain(reason))
    }
  }

  const prepare = () =>
    attempt(async () => {
      const { microphone, notifications } = await recorder.prepare()
      setQuiet(!notifications)
      setMicrophoneOff(!microphone)
      setReminding(microphone)
    })

  const start = async () => {
    setReminding(false)
    await attempt(recorder.start)
    await askStatus()
  }

  const stop = async () => {
    await attempt(recorder.stop)
    await askStatus()
  }

  if (!status) return null

  return (
    <>
      <h1>AfterWords</h1>
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
      {microphoneOff && idle && (
        <div className="notice" role="alert">
          <p>AfterWords may not use the microphone. Switch it on in Settings, then come back.</p>
          <button onClick={() => void attempt(recorder.openSettings)}>Open Settings</button>
        </div>
      )}
      {idle ? (
        <>
          <Recordings recordings={recordings} attempt={attempt} refresh={refresh} />
          <footer>
            <button className="record" onClick={() => void prepare()}>
              Record
            </button>
          </footer>
        </>
      ) : (
        <RecordingNow status={status} onStop={stop} onResume={() => attempt(recorder.resume)} />
      )}
      {reminding && <Reminder quiet={quiet} onStart={() => void start()} onCancel={() => setReminding(false)} />}
    </>
  )
}

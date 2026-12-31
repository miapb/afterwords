import { useEffect, useState } from 'react'
import { Home } from './Home.tsx'
import { RecordingNow } from './RecordingNow.tsx'
import { RecordingPage } from './RecordingPage.tsx'
import { Reminder } from './Reminder.tsx'
import { recorder, type Recording } from './recorder.ts'
import { Settings } from './Settings.tsx'
import { Setup } from './Setup.tsx'
import { speech } from './speech.ts'
import { usePage } from './usePage.ts'
import { usePoll } from './usePoll.ts'
import { Welcome } from './Welcome.tsx'
import { explain } from './words.ts'

/** How far the person is at the start. Kept in the app's own storage. */
type Start = 'welcome' | 'setup' | 'done'
const START = 'start'

export function App() {
  const [start, setStart] = useState(() => (localStorage.getItem(START) as Start | null) ?? 'welcome')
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

  const record = async () => {
    setReminding(false)
    await attempt(recorder.start)
    await askStatus()
  }

  const stop = async () => {
    await attempt(recorder.stop)
    await askStatus()
  }

  const go = (next: Start) => {
    localStorage.setItem(START, next)
    setStart(next)
  }

  if (!status) return null

  return (
    <>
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
      {!idle && <RecordingNow status={status} onStop={stop} onResume={() => attempt(recorder.resume)} />}
      {idle && start === 'welcome' && <Welcome onStart={() => go('setup')} />}
      {idle && start === 'setup' && <Setup attempt={attempt} onDone={() => go('done')} />}
      {idle && start === 'done' && (
        <Pages recordings={recordings} attempt={attempt} refresh={refresh} onRecord={() => void prepare()} />
      )}
      {reminding && <Reminder quiet={quiet} onStart={() => void record()} onCancel={() => setReminding(false)} />}
    </>
  )
}

interface PagesProps {
  /** Empty while they are being read. */
  recordings: Recording[] | null
  attempt: (action: () => Promise<unknown>) => Promise<void>
  refresh: () => Promise<void>
  onRecord: () => void
}

function Pages({ recordings, attempt, refresh, onRecord }: PagesProps) {
  const page = usePage()
  const [player, askPlayer] = usePoll(recorder.player, 500)
  const [state, askState] = usePoll(speech.state, 500)
  const act = (action: () => Promise<unknown>) =>
    void attempt(async () => {
      await action()
      await Promise.all([askPlayer(), askState()])
    })

  if (!recordings) return null
  if (page === 'settings') return <Settings state={state} act={act} />
  const recording = recordings.find(({ id }) => id === page)
  if (recording) {
    return (
      <RecordingPage
        key={recording.id}
        recording={recording}
        player={player}
        state={state}
        act={act}
        refresh={refresh}
      />
    )
  }
  return (
    <>
      <Home recordings={recordings} state={state} act={act} />
      <footer>
        <button className="record" onClick={onRecord}>
          <span className="dot" aria-hidden="true" />
          New recording
        </button>
      </footer>
    </>
  )
}

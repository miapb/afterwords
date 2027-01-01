import { isTauri } from '@tauri-apps/api/core'
import { useEffect, useState, type ReactNode } from 'react'
import { errorText } from '../api/errors'
import { useDownloadSpeechModel, useSpeechModel } from '../api/queries'
import type { SpeechModelStatus } from '../api/types'
import { Button } from '../components/Button'
import { Icon } from '../components/Icon'
import { LogoMark } from '../components/LogoMark'
import { ProgressBar } from '../components/ProgressBar'
import { ErrorState, Loading } from '../components/States'
import { APP_NAME } from '../lib/appName'
import { downloadedText } from '../lib/status'
import styles from './PhoneStart.module.css'
import { askForMicrophone, openPhoneSettings, recorderStatus } from './recorder'

/** How far the person is at the start. */
type Step = 'welcome' | 'setup' | 'done'
const KEY = 'start'

function readStep(): Step {
  const saved = localStorage.getItem(KEY)
  return saved === 'setup' || saved === 'done' ? saved : 'welcome'
}

/** The first pages on a phone: what AfterWords is, then the microphone and the speech model. After that, the app. */
export function PhoneStart({ children }: { children: ReactNode }) {
  const [step, setStep] = useState(readStep)
  const go = (next: Step) => {
    localStorage.setItem(KEY, next)
    setStep(next)
  }
  const recording = useRecordingAlready()
  if (recording) return children
  if (step === 'welcome') return <Welcome onStart={() => go('setup')} />
  if (step === 'setup') return <Setup onDone={() => go('done')} />
  return children
}

/** A recording that goes on while the app was closed is what the person came back for. */
function useRecordingAlready(): boolean {
  const [recording, setRecording] = useState(false)
  useEffect(() => {
    if (!isTauri()) return
    const look = () => {
      if (document.hidden) return
      recorderStatus().then(
        ({ state }) => {
          if (state !== 'idle') setRecording(true)
        },
        () => undefined,
      )
    }
    look()
    document.addEventListener('visibilitychange', look)
    return () => document.removeEventListener('visibilitychange', look)
  }, [])
  return recording
}

function Brand() {
  return (
    <div className={styles.brand}>
      <LogoMark className={styles.mark} />
      {APP_NAME}
    </div>
  )
}

const LINES = [
  ['0:04', 'We aren’t ready.'],
  ['0:09', 'Then let’s move it.'],
  ['0:12', 'Makes sense.'],
]

function Welcome({ onStart }: { onStart: () => void }) {
  // Asked for already here, so that the next page is there at once.
  useSpeechModel(true)
  return (
    <main className={styles.page}>
      <Brand />
      <h1 className={styles.title}>Talk now, read later.</h1>
      <p>Put your phone on the table. AfterWords records the meeting and writes out what was said, right here on your phone.</p>
      <div className={styles.talk} aria-hidden="true">
        <div className={styles.bars}>
          <i />
          <i />
          <i />
          <i />
        </div>
        <div>
          {LINES.map(([at, text]) => (
            <p key={at}>
              <b>{at}</b> {text}
            </p>
          ))}
        </div>
      </div>
      <Button variant="primary" className={styles.big} onClick={onStart}>
        Get started
      </Button>
      <p className={styles.small}>Free and open source. No account.</p>
    </main>
  )
}

/** The two things that a recording needs. The engine for summaries is asked for in the app, as on the PC. */
function Setup({ onDone }: { onDone: () => void }) {
  const microphone = useMicrophone()
  const speech = useSpeechModel(true)
  const model = speech.data
  const download = useDownloadSpeechModel()
  const problem = download.error ? errorText(download.error) : model?.error
  return (
    <main className={styles.page}>
      <Brand />
      <h1 className={styles.title}>Get started</h1>
      <p>{model?.present && microphone ? 'That was all. You can record now.' : 'Two things, once. Then you can record.'}</p>
      <ol className={styles.steps}>
        <Item number={1} done={microphone === true} title="Let AfterWords hear you">
          <p>It listens only while you record.</p>
          {microphone === false && (
            <div className={styles.notice} role="alert">
              <p>AfterWords may not use the microphone. Switch it on in Settings, then come back.</p>
              <Button onClick={() => void openPhoneSettings()}>Open Settings</Button>
            </div>
          )}
        </Item>
        {model && (
          <Item number={2} done={model.present} title={model.downloading ? 'Getting the speech model' : 'Download the speech model'}>
            <Model model={model} />
            {problem && !model.downloading && (
              <p className={styles.notice} role="alert">
                Not downloaded: {problem}
              </p>
            )}
          </Item>
        )}
      </ol>
      {!model && (speech.isError ? <ErrorState title="The speech model could not be checked" error={speech.error} onRetry={() => void speech.refetch()} /> : <Loading label="Getting ready" />)}
      {!model && speech.isError && (
        <Button variant="ghost" className={styles.big} onClick={onDone}>
          Do this later
        </Button>
      )}
      {model?.present && (
        <Button variant="primary" className={styles.big} onClick={onDone}>
          Open {APP_NAME}
        </Button>
      )}
      {model?.downloading && (
        <Button className={styles.big} onClick={onDone}>
          Look around while you wait
        </Button>
      )}
      {model && !model.present && !model.downloading && (
        <>
          <Button variant="primary" className={styles.big} disabled={download.isPending} onClick={() => download.mutate()}>
            Download
          </Button>
          <Button variant="ghost" className={styles.big} onClick={onDone}>
            Do this later
          </Button>
        </>
      )}
    </main>
  )
}

function Model({ model }: { model: SpeechModelStatus }) {
  if (model.downloading)
    return (
      <>
        <p>Keep AfterWords open until it is done. If it stops, it goes on where it was.</p>
        <ProgressBar value={model.progress ?? 0} label="Downloading the speech model" working={model.progress == null} />
        <p className={styles.small}>{downloadedText(model.progress ?? null, model.download_bytes)}</p>
      </>
    )
  const size = downloadedText(null, model.download_bytes)
  return (
    <p>
      It turns speech into text on your phone, so the sound never has to leave it.
      {!model.present && size && ` ${size}, best on Wi‑Fi.`}
    </p>
  )
}

/** Whether AfterWords may use it; null until the person has answered. Asked again when they come back from Settings. */
function useMicrophone(): boolean | null {
  const [allowed, setAllowed] = useState<boolean | null>(null)
  useEffect(() => {
    let gone = false
    const ask = () => {
      if (document.hidden) return
      const asked = isTauri() ? askForMicrophone().then((a) => a.microphone) : Promise.resolve(true)
      void asked.catch(() => null).then((answer) => {
        if (!gone) setAllowed(answer)
      })
    }
    ask()
    document.addEventListener('visibilitychange', ask)
    return () => {
      gone = true
      document.removeEventListener('visibilitychange', ask)
    }
  }, [])
  return allowed
}

function Item({ number, title, done, children }: { number: number; title: string; done: boolean; children: ReactNode }) {
  return (
    <li>
      <span className={styles.number}>
        {done ? (
          <>
            <Icon name="check" size={26} />
            <span className="visually-hidden">Done</span>
          </>
        ) : (
          number
        )}
      </span>
      <div>
        <h2>{title}</h2>
        {children}
      </div>
    </li>
  )
}

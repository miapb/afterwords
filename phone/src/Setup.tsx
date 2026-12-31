import { useEffect, useEffectEvent, useState, type ReactNode } from 'react'
import { Brand, Icon } from './Icon.tsx'
import { recorder } from './recorder.ts'
import { speech, type Speech } from './speech.ts'
import { usePoll } from './usePoll.ts'
import { explain, megabytes } from './words.ts'

interface Props {
  attempt: (action: () => Promise<unknown>) => Promise<void>
  onDone: () => void
}

/** The two things that AfterWords needs: the microphone and the speech model. */
export function Setup({ attempt, onDone }: Props) {
  const [microphone, setMicrophone] = useState<boolean | null>(null)
  const [state, askState] = usePoll(speech.state, 500)
  const ask = () => attempt(async () => setMicrophone((await recorder.prepare()).microphone))
  const askFirst = useEffectEvent(() => void ask())
  useEffect(() => askFirst(), [])

  const openSettings = () => {
    // Asks again when the person comes back.
    const back = () => {
      if (document.hidden) return
      document.removeEventListener('visibilitychange', back)
      void ask()
    }
    document.addEventListener('visibilitychange', back)
    void attempt(recorder.openSettings)
  }

  return (
    <main className="welcome">
      <Brand />
      <h1>Get started</h1>
      <p>{state?.modelHere && microphone ? 'That was all. You can record now.' : 'Two things, once. Then you can record.'}</p>
      <ol className="setup">
        <Step number={1} done={microphone === true} title="Let AfterWords hear you">
          <p>It listens only while you record.</p>
          {microphone === false && (
            <div className="notice" role="alert">
              <p>AfterWords may not use the microphone. Switch it on in Settings, then come back.</p>
              <button onClick={openSettings}>Open Settings</button>
            </div>
          )}
        </Step>
        {state && <ModelStep state={state} />}
      </ol>
      {state?.modelHere && (
        <button className="primary big" onClick={onDone}>
          Open AfterWords
        </button>
      )}
      {state?.downloading && (
        <button className="big" onClick={onDone}>
          Look around while you wait
        </button>
      )}
      {state && !state.modelHere && !state.downloading && (
        <>
          <button className="primary big" onClick={() => void attempt(speech.download).then(askState)}>
            Download
          </button>
          <button className="later" onClick={onDone}>
            Do this later
          </button>
        </>
      )}
    </main>
  )
}

function ModelStep({ state }: { state: Speech }) {
  if (state.downloading) {
    return (
      <Step number={2} title="Getting the speech model">
        <p>Keep AfterWords open until it is done. If it stops, it goes on where it was.</p>
        <Progress state={state} />
      </Step>
    )
  }
  return (
    <Step number={2} done={state.modelHere} title="Download the speech model">
      <p>
        It turns speech into text on your phone, so the sound never has to leave it.
        {!state.modelHere && ` ${megabytes(state.modelBytes)} MB, best on Wi‑Fi.`}
      </p>
      {state.downloadError && (
        <p className="notice" role="alert">
          {explain(state.downloadError)}
        </p>
      )}
    </Step>
  )
}

/** How far the download is. */
export function Progress({ state }: { state: Speech }) {
  return (
    <div className="progress">
      <progress aria-label="Download" value={state.progress} max={1} />
      <p className="spread muted small">
        <span>
          {megabytes(state.progress * state.modelBytes)} of {megabytes(state.modelBytes)} MB
        </span>
        <span>{Math.floor(state.progress * 100)} %</span>
      </p>
    </div>
  )
}

interface StepProps {
  number: number
  title: string
  done?: boolean
  children: ReactNode
}

function Step({ number, title, done = false, children }: StepProps) {
  return (
    <li>
      <span className="number">{done ? <Icon name="done" label="Done" /> : number}</span>
      <div>
        <h2>{title}</h2>
        {children}
      </div>
    </li>
  )
}

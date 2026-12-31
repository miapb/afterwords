import { clock, explain } from './words.ts'
import { speech, type Speech } from './speech.ts'

interface Props {
  id: string
  state: Speech
  act: (action: () => Promise<unknown>) => void
}

/** The transcript of one recording, or the way to it. */
export function Transcript({ id, state, act }: Props) {
  const written = state.written?.id === id ? state.written : null
  if (state.doing || !state.modelHere) return null
  return (
    <>
      {written && (
        <section aria-label="Transcript">
          {written.lines.length === 0 && <p>Nobody speaks in this recording.</p>}
          {written.lines.map((line) => (
            <p key={line.atS}>
              <span className="muted">{clock(line.atS * 1000)}</span> {line.text}
            </p>
          ))}
          <p className="muted">
            Written in {clock(written.tookS * 1000)}, for {clock(written.recordingS * 1000)} of sound with{' '}
            {clock(written.speechS * 1000)} of talk. Memory: {written.memoryMb} MB.
          </p>
        </section>
      )}
      <div className="buttons">
        <button onClick={() => act(() => speech.write(id))}>
          {written ? 'Write it again' : 'Write the transcript'}
        </button>
      </div>
    </>
  )
}

/** Above the recordings: the speech model, and what goes on now. */
export function SpeechNow({ state, act }: Omit<Props, 'id'>) {
  const percent = `${Math.floor(state.progress * 100)} %`
  if (state.doing === 'download') {
    return <Going label="Downloading the speech model" percent={percent} progress={state.progress} />
  }
  if (state.doing === 'write') {
    return <Going label="Writing the transcript" percent={percent} progress={state.progress} />
  }
  return (
    <>
      {state.error && (
        <p className="notice" role="alert">
          {explain(state.error)}
        </p>
      )}
      {!state.modelHere && (
        <article aria-label="Speech model">
          <p>To write transcripts on this phone, AfterWords needs a speech model. Your recordings stay here.</p>
          <div className="buttons">
            <button onClick={() => act(speech.download)}>
              Download it ({Math.round(state.modelBytes / 1e6)} MB)
            </button>
          </div>
        </article>
      )}
    </>
  )
}

function Going({ label, percent, progress }: { label: string; percent: string; progress: number }) {
  return (
    <article aria-label={label}>
      <p>
        {label}: {percent}
      </p>
      <progress aria-label={label} value={progress} max={1} />
      <p className="muted">Keep AfterWords open until it is done.</p>
    </article>
  )
}

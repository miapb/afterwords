import { Progress } from './Setup.tsx'
import { speech, type Speech } from './speech.ts'
import { explain, megabytes } from './words.ts'

interface Props {
  state: Speech
  act: (action: () => Promise<unknown>) => void
}

/** The way to the speech model, for who skipped it at the start. Nothing when it is here. */
export function SpeechModel({ state, act }: Props) {
  if (state.modelHere) return null
  if (state.downloading) {
    return (
      <article className="box" aria-label="Getting the speech model">
        <b>Getting the speech model</b>
        <Progress state={state} />
        <p className="muted">Keep AfterWords open until it is done. Your transcripts are written after that.</p>
      </article>
    )
  }
  return (
    <article className="box" aria-label="Speech model">
      <b>Get transcripts on this phone</b>
      {state.downloadError ? (
        <p role="alert">{explain(state.downloadError)}</p>
      ) : (
        <p className="muted">
          AfterWords needs a speech model for that, once. {megabytes(state.modelBytes)} MB, best on Wi‑Fi.
        </p>
      )}
      <button className="soft" onClick={() => act(speech.download)}>
        Download
      </button>
    </article>
  )
}

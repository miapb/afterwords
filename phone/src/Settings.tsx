import { BackBar } from './BackBar.tsx'
import { recorder } from './recorder.ts'
import type { Speech } from './speech.ts'
import { SpeechModel } from './SpeechModel.tsx'

interface Props {
  state: Speech | null
  act: (action: () => Promise<unknown>) => void
}

export function Settings({ state, act }: Props) {
  return (
    <main>
      <BackBar />
      <h1>Settings</h1>
      {state && (
        <section aria-labelledby="model">
          <h2 id="model">Speech model</h2>
          {state.modelHere && <p>It is on this phone, so transcripts work without the internet.</p>}
          <SpeechModel state={state} act={act} />
        </section>
      )}
      <section aria-labelledby="log">
        <h2 id="log">If something goes wrong</h2>
        <p>The log says what the recorder did and when. It holds no sound and no names.</p>
        <button onClick={() => act(recorder.shareLog)}>Share the log</button>
      </section>
    </main>
  )
}

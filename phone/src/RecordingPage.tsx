import { useState } from 'react'
import { BackBar } from './BackBar.tsx'
import { Icon } from './Icon.tsx'
import { ANDROID } from './phone.ts'
import { recorder, type Player, type Recording } from './recorder.ts'
import { speech, type Speech } from './speech.ts'
import { SpeechModel } from './SpeechModel.tsx'
import { goHome } from './usePage.ts'
import { useTranscript } from './useTranscript.ts'
import { clock, durationMs, explain, lengthOf, remarks, stage, startedAt, when } from './words.ts'

interface Props {
  recording: Recording
  player: Player | null
  state: Speech | null
  act: (action: () => Promise<unknown>) => void
  refresh: () => Promise<void>
}

export function RecordingPage({ recording, player, state, act, refresh }: Props) {
  const [deleting, setDeleting] = useState(false)
  const { id } = recording
  const title = startedAt(recording)
  const length = durationMs(recording)
  const plays = player?.id === id
  const position = plays ? player.positionMs : 0
  return (
    <main>
      <BackBar />
      <h1>{when(recording)}</h1>
      <p className="muted">
        {title} · {lengthOf(length)}
      </p>
      {remarks(recording).map((remark) => (
        <p key={remark}>{remark}</p>
      ))}
      <div className="player">
        {plays ? (
          <button className="round" aria-label="Stop" onClick={() => act(recorder.stopPlaying)}>
            <Icon name="stop" />
          </button>
        ) : (
          <button className="round" aria-label="Play" onClick={() => act(() => recorder.play(id, 0))}>
            <Icon name="play" />
          </button>
        )}
        <input
          type="range"
          aria-label="Position"
          aria-valuetext={clock(position)}
          min={0}
          max={length}
          step={1000}
          value={position}
          onChange={(event) => {
            const from = Number(event.target.value)
            act(() => recorder.play(id, from))
          }}
        />
        <span>{clock(plays ? position : length)}</span>
      </div>
      {deleting ? (
        <div className="box">
          <p>Delete this recording from the phone? If you just shared it, check first that it has arrived.</p>
          <div className="buttons">
            <button className="danger" onClick={() => act(() => recorder.remove(id).then(refresh).then(goHome))}>
              Delete for good
            </button>
            <button onClick={() => setDeleting(false)}>Keep</button>
          </div>
        </div>
      ) : (
        <div className="buttons">
          <button onClick={() => act(() => recorder.share(id, `AfterWords ${title}`))}>Share</button>
          <button onClick={() => setDeleting(true)}>Delete</button>
        </div>
      )}
      {state && <Written id={id} state={state} act={act} />}
    </main>
  )
}

/** What was said, as far as it is written, and what happens with the rest. */
function Written({ id, state, act }: { id: string; state: Speech; act: Props['act'] }) {
  const transcript = useTranscript(id, state)
  const now = stage(id, state)
  const writing = state.writing === id
  const fault = state.failed[id]
  const done = transcript?.done && !writing
  return (
    <section aria-labelledby="transcript">
      <h2 id="transcript">Transcript</h2>
      <SpeechModel state={state} act={act} />
      {writing && (
        <article className="box" aria-label="Writing the transcript">
          <b>{now}</b>
          <progress aria-label="Transcript" value={state.progress} max={1} />
          <p className="muted">
            {ANDROID
              ? 'You can lock the phone or use other apps. It goes on by itself.'
              : 'Keep AfterWords open. If you lock the phone or leave, it goes on when you come back.'}
          </p>
        </article>
      )}
      {fault && (
        <div className="notice" role="alert">
          <p>{explain(fault)}</p>
          <button onClick={() => act(() => speech.again(id))}>Try again</button>
        </div>
      )}
      {now && !writing && !fault && state.modelHere && <p className="muted">{now}. The newest is written first.</p>}
      {transcript && transcript.lines.length > 0 && (
        <ol className="lines">
          {transcript.lines.map((line, i) => (
            <li key={i}>
              <span className="muted">{clock(line.atS * 1000)}</span> {line.text}
            </li>
          ))}
        </ol>
      )}
      {done && (
        <>
          {transcript.lines.length === 0 && <p>Nobody speaks in this recording.</p>}
          <p className="muted small">
            Written in {clock(transcript.tookS * 1000)}, for {clock(transcript.recordingS * 1000)} of sound with{' '}
            {clock(transcript.speechS * 1000)} of talk. Memory: {transcript.memoryMb} MB.
          </p>
          {state.modelHere && <button onClick={() => act(() => speech.again(id))}>Write it again</button>}
        </>
      )}
    </section>
  )
}

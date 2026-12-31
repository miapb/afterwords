import { Brand, Icon } from './Icon.tsx'
import type { Recording } from './recorder.ts'
import type { Speech } from './speech.ts'
import { SpeechModel } from './SpeechModel.tsx'
import { useTranscript } from './useTranscript.ts'
import { durationMs, lengthOf, remarks, stage, when } from './words.ts'

interface Props {
  recordings: Recording[]
  state: Speech | null
  act: (action: () => Promise<unknown>) => void
}

export function Home({ recordings, state, act }: Props) {
  const [latest, ...earlier] = recordings
  return (
    <main>
      <div className="top">
        <Brand />
        <a className="round" href="#/settings" role="button" aria-label="Settings">
          <Icon name="settings" />
        </a>
      </div>
      {latest ? (
        <Latest key={latest.id} recording={latest} state={state} />
      ) : (
        <div className="hero">
          <h1>Record your first meeting</h1>
          <p>Put the phone on the table and press New recording. It goes on when you lock the screen.</p>
        </div>
      )}
      {state && <SpeechModel state={state} act={act} />}
      {!latest && (
        <section aria-labelledby="meetings">
          <h2 id="meetings">Your meetings</h2>
          <p className="muted">They will be here, with what was said. Everything is saved on this phone.</p>
        </section>
      )}
      {earlier.length > 0 && (
        <section aria-labelledby="earlier">
          <h2 id="earlier">Earlier meetings</h2>
          <ul className="rows">
            {earlier.map((recording) => (
              <Row key={recording.id} recording={recording} state={state} />
            ))}
          </ul>
        </section>
      )}
    </main>
  )
}

function Latest({ recording, state }: { recording: Recording; state: Speech | null }) {
  const transcript = useTranscript(recording.id, state)
  const text = transcript?.lines.map((line) => line.text).join(' ')
  const now = stage(recording.id, state)
  return (
    <a className="hero" href={`#/${recording.id}`}>
      <h1>{when(recording)}</h1>
      <span>{lengthOf(durationMs(recording))}</span>
      {remarks(recording).map((remark) => (
        <span key={remark}>{remark}</span>
      ))}
      {text && <span className="excerpt">{text}</span>}
      {now && <b>{now}</b>}
      {state?.writing === recording.id && <progress aria-label={now ?? undefined} value={state.progress} max={1} />}
      <span className="open">Open meeting</span>
    </a>
  )
}

function Row({ recording, state }: { recording: Recording; state: Speech | null }) {
  const date = new Date(recording.started_at)
  const [remark] = remarks(recording)
  const now = stage(recording.id, state)
  return (
    <li>
      <a href={`#/${recording.id}`}>
        <span className="date" aria-hidden="true">
          <b>{date.getDate()}</b>
          {date.toLocaleDateString('en-GB', { month: 'short' })}
        </span>
        <span className="text">
          <b>{when(recording)}</b>
          <span className="muted">{lengthOf(durationMs(recording))}</span>
          {remark && <span className="muted">{remark}</span>}
          {now && <span className="muted">{now}</span>}
        </span>
        <Icon name="chevron" />
      </a>
    </li>
  )
}

import { useState } from 'react'
import { recorder, type Recording } from './recorder.ts'
import { usePoll } from './usePoll.ts'
import { clock, durationMs, remarks, startedAt } from './words.ts'

interface Props {
  /** Empty while they are being read. */
  recordings: Recording[] | null
  attempt: (action: () => Promise<unknown>) => Promise<void>
  refresh: () => Promise<void>
}

export function Recordings({ recordings, attempt, refresh }: Props) {
  const [player, askPlayer] = usePoll(recorder.player, 500)

  const act = (action: () => Promise<unknown>) =>
    void attempt(async () => {
      await action()
      await askPlayer()
    })

  return (
    <main>
      {recordings?.length === 0 && <p className="muted">Nothing recorded yet. Press Record to start.</p>}
      <ul>
        {recordings?.map((recording) => (
          <Item
            key={recording.id}
            recording={recording}
            positionMs={player?.id === recording.id ? player.positionMs : null}
            act={act}
            refresh={refresh}
          />
        ))}
      </ul>
      <button className="quiet" onClick={() => act(recorder.shareLog)}>
        Share the log
      </button>
      <p className="muted">
        The log says what the recorder did and when. It holds no sound and no names.
      </p>
    </main>
  )
}

interface ItemProps {
  recording: Recording
  /** Empty when it doesn't play. */
  positionMs: number | null
  act: (action: () => Promise<unknown>) => void
  refresh: () => Promise<void>
}

function Item({ recording, positionMs, act, refresh }: ItemProps) {
  const [deleting, setDeleting] = useState(false)
  const title = startedAt(recording)
  const length = durationMs(recording)
  const { id } = recording
  return (
    <li>
      <article aria-label={title}>
        <h2>{title}</h2>
        <p className="muted">{clock(length)}</p>
        {remarks(recording).map((remark) => (
          <p key={remark}>{remark}</p>
        ))}
        {positionMs !== null && (
          <label className="position">
            {clock(positionMs)}
            <input
              type="range"
              aria-label="Position"
              aria-valuetext={clock(positionMs)}
              min={0}
              max={length}
              step={1000}
              value={positionMs}
              onChange={(event) => {
                const from = Number(event.target.value)
                act(() => recorder.play(id, from))
              }}
            />
          </label>
        )}
        {deleting ? (
          <>
            <p>If you just shared it, check first that it has arrived.</p>
            <div className="buttons">
              <button className="danger" onClick={() => act(() => recorder.remove(id).then(refresh))}>
                Delete for good
              </button>
              <button onClick={() => setDeleting(false)}>Keep</button>
            </div>
          </>
        ) : (
          <div className="buttons">
            {positionMs === null ? (
              <button onClick={() => act(() => recorder.play(id, 0))}>Play</button>
            ) : (
              <button onClick={() => act(recorder.stopPlaying)}>Stop</button>
            )}
            <button onClick={() => act(() => recorder.share(id, `AfterWords ${title}`))}>Share</button>
            <button onClick={() => setDeleting(true)}>Delete</button>
          </div>
        )}
      </article>
    </li>
  )
}

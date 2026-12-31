import { Brand } from './Icon.tsx'

const LINES = [
  ['0:04', 'We aren’t ready.'],
  ['0:09', 'Then let’s move it.'],
  ['0:12', 'Makes sense.'],
]

/** The first thing people see, once. */
export function Welcome({ onStart }: { onStart: () => void }) {
  return (
    <main className="welcome">
      <Brand />
      <h1>Talk now, read later.</h1>
      <p>
        Put your phone on the table. AfterWords records the meeting and writes out what was said, right here on your
        phone.
      </p>
      <div className="talk" aria-hidden="true">
        <div className="bars">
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
      <button className="primary big" onClick={onStart}>
        Get started
      </button>
      <p className="muted small">Free and open source. No account.</p>
    </main>
  )
}

import { use, useEffect, useRef } from 'react'
import { useSetup } from '../../api/queries'
import { ENGINES_SECTION_ID, OpenSettingsContext } from '../../app/openSettings'
import { APP_NAME } from '../../lib/appName'
import { cx } from '../../lib/cx'
import { isPhone } from '../../lib/system'
import { WAVE } from './wave'
import home from './Home.module.css'
import styles from './FirstHome.module.css'

const STEPS = [
  ['Record', 'Start a recording when the meeting starts. Your notes go beside it.'],
  // The phone doesn't tell voices apart yet.
  ['Transcribe', isPhone() ? 'The speech is written out on this phone.' : 'The speech is written out on this PC, with who said what.'],
  ['Follow up', 'You get a summary, action items and decisions to go through.'],
] as const

/** How the first-run setup ended in this run, if it was shown at all. */
export type SetupNote = 'done' | 'later' | null

interface Props {
  setupNote: SetupNote
  /** The setup screen just closed: the page takes focus once, then calls back. */
  takeFocus: boolean
  onFocused: () => void
  /** Null while a recording cannot be started from here; the recorder says why. */
  onRecord: (() => void) | null
  onImport: () => void
}

/** Home before the first meeting: laid out like the home page, with the first recording in the latest meeting's place. */
export function FirstHome({ setupNote, takeFocus, onFocused, onRecord, onImport }: Props) {
  const openSettings = use(OpenSettingsContext)
  // Once an engine is set up in Settings, the note has nothing left to say.
  const setup = useSetup()
  const engineMissing = setupNote === 'later' && setup.data?.setup_done !== true
  const title = useRef<HTMLHeadingElement>(null)
  const later = useRef<HTMLParagraphElement>(null)
  // Right after the setup screen, the page takes focus where it starts, or at the note that summaries wait.
  useEffect(() => {
    if (!takeFocus) return
    if (later.current) later.current.focus()
    else title.current?.focus()
    onFocused()
  }, [takeFocus, setupNote, onFocused])

  return (
    <section className={home.home} aria-labelledby="first-home-title">
      <h1 ref={title} id="first-home-title" className={cx(home.title, styles.title)} tabIndex={-1}>
        Welcome to {APP_NAME}
      </h1>
      <div className={home.columns}>
        <div className={home.wide}>
          <div className={home.hero}>
            <span className={home.heroWave} aria-hidden="true">
              {WAVE.map((h, i) => (
                <span key={i} style={{ height: `${String(h)}%` }} />
              ))}
            </span>
            <span className={home.heroLabel}>
              {setupNote === 'done' ? 'Setup is done' : 'Ready when you are'}
            </span>
            <h2 className={cx(home.heroTitle, styles.heroTitle)}>Record your first meeting</h2>
            <p className={cx(home.heroText, styles.heroText)}>
              Start when the meeting starts{!isPhone() && ', or bring in a recording you already have'}. Your meetings will appear here.
            </p>
            <div className={styles.actions}>
              <button
                type="button"
                className={cx(styles.record, 'press')}
                // Stays focusable while a recording cannot start; the button in the side menu or top bar says why.
                aria-disabled={onRecord ? undefined : 'true'}
                onClick={() => onRecord?.()}
              >
                <span className={styles.dot} aria-hidden="true" />
                New recording
              </button>
              {!isPhone() && (
                <button type="button" className={cx(styles.import, 'press')} onClick={onImport}>
                  From an audio file
                </button>
              )}
            </div>
          </div>
          {engineMissing && (
            <div className={styles.note}>
              <p ref={later} className={styles.noteText} tabIndex={-1}>
                Summaries need an engine. Set one up in Settings when you are ready.
              </p>
              <button type="button" className={styles.noteLink} onClick={() => openSettings(ENGINES_SECTION_ID)}>
                Set up an engine
              </button>
            </div>
          )}
          <section className={home.group} aria-labelledby="first-home-steps">
            <h2 id="first-home-steps" className={home.heading}>
              How it works
            </h2>
            <ol className={home.rows}>
              {STEPS.map(([name, text], i) => (
                <li key={name} className={styles.step}>
                  <span className={cx(styles.number, 'num')} aria-hidden="true">
                    {i + 1}
                  </span>
                  <span className={home.text}>
                    <span className={home.main}>{name}</span>
                    <span className={home.meta}>{text}</span>
                  </span>
                </li>
              ))}
            </ol>
          </section>
        </div>
        <section className={cx(home.group, home.side)} aria-labelledby="first-home-items">
          <h2 id="first-home-items" className={home.heading}>
            Action items
          </h2>
          <div className={home.box}>
            <p className={styles.empty}>Action items from your meetings gather here, so you can tick them off as you go.</p>
          </div>
        </section>
      </div>
    </section>
  )
}

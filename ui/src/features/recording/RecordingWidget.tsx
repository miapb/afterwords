import { useEffect } from 'react'
import { errorText } from '../../api/errors'
import { useLiveState, useRecordingControls } from '../../api/queries'
import { useTheme } from '../../app/useTheme'
import { Icon } from '../../components/Icon'
import { cx } from '../../lib/cx'
import { formatClock } from '../../lib/format'
import { saveProblemText, stopProblemText } from '../../lib/status'
import { fitWidget, openMainWindow } from '../../shell/shell'
import pill from './RecordingPill.module.css'
import styles from './RecordingWidget.module.css'

/** The recorder as its own small window, on top of other apps while the main window is away. */
export function RecordingWidget() {
  useTheme()
  // Larger text makes the whole page larger, and leaves less room in a window of the same size.
  useEffect(() => {
    const fit = () => void fitWidget(window.devicePixelRatio)
    fit()
    window.addEventListener('resize', fit)
    return () => window.removeEventListener('resize', fit)
  }, [])
  const recording = useLiveState().snapshot?.recording
  const { pause, resume, stop } = useRecordingControls()
  const active = recording?.active === true && recording.state !== 'stopped'
  const paused = active && recording.state === 'paused'
  const busy = pause.isPending || resume.isPending || stop.isPending
  // A button that waits keeps the focus, so the next press of the key reaches it: `disabled` would drop it.
  const press = (action: { mutate: () => void }) => {
    if (!busy) action.mutate()
  }
  const error = pause.error ?? resume.error ?? stop.error
  const unsaved = active ? saveProblemText(recording.save_problem) : stopProblemText(recording)
  const clock = active ? formatClock(recording.elapsed_ms) : ''
  return (
    // The window is dragged by anything that is not a button.
    <div className={styles.widget} role="region" aria-label="Recorder" data-tauri-drag-region>
      <svg className={styles.logo} viewBox="0 0 32 32" aria-hidden="true" data-tauri-drag-region>
        <g fill="currentColor" className={active && !paused ? styles.moving : undefined}>
          <rect x="5" y="13" width="2" height="6" rx="1" />
          <rect x="9" y="10" width="2" height="12" rx="1" />
          <rect x="13" y="7" width="2" height="18" rx="1" />
          <rect x="17" y="11" width="2" height="10" rx="1" />
        </g>
        <g fill="currentColor" opacity="0.6">
          <rect x="21" y="11" width="7" height="2" rx="1" />
          <rect x="21" y="15" width="7" height="2" rx="1" />
          <rect x="21" y="19" width="5" height="2" rx="1" />
        </g>
      </svg>
      <span className={cx(pill.dot, paused ? pill.dotPaused : active && pill.dotLive)} aria-hidden="true" data-tauri-drag-region />
      {error ? (
        <span className={styles.text} role="alert" title={errorText(error)} data-tauri-drag-region>
          {errorText(error)}
        </span>
      ) : unsaved ? (
        <span className={styles.text} role="alert" title={unsaved.full} data-tauri-drag-region>
          {unsaved.short}
        </span>
      ) : (
        active && (
          <span
            className={cx(pill.clock, styles.clock, 'num')}
            aria-label={`${paused ? 'Paused at' : 'Elapsed'} ${clock}`}
            title={paused ? 'Paused' : undefined}
            data-tauri-drag-region
          >
            {clock}
          </span>
        )
      )}
      {paused ? (
        <button type="button" className={cx(pill.round, 'press')} aria-label="Resume recording" title="Resume" onClick={() => press(resume)} aria-disabled={busy}>
          <Icon name="play" size={14} />
        </button>
      ) : (
        <button type="button" className={cx(pill.round, 'press')} aria-label="Pause recording" title="Pause" onClick={() => press(pause)} aria-disabled={busy} disabled={!active}>
          <Icon name="pause" size={14} />
        </button>
      )}
      <button type="button" className={cx(pill.stop, 'press')} onClick={() => press(stop)} aria-disabled={busy} disabled={!active}>
        <Icon name="stop" size={12} />
        Stop
      </button>
      <button type="button" className={cx(styles.open, 'press')} aria-label="Open AfterWords" title="Open AfterWords" onClick={() => void openMainWindow()}>
        <Icon name="open" size={15} />
      </button>
    </div>
  )
}

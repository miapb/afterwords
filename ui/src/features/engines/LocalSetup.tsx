import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { errorText } from '../../api/errors'
import { keys, testEngine, useChangeSummaryModel, useSummaryModel } from '../../api/queries'
import type { SummaryModelStatus } from '../../api/types'
import { Button } from '../../components/Button'
import { Popover } from '../../components/Popover'
import { ProgressBar } from '../../components/ProgressBar'
import { ErrorState, Loading } from '../../components/States'
import { cx } from '../../lib/cx'
import { downloadedGigabytes, downloadText, gigabytes } from '../../lib/summaryModel'
import floating from '../../components/Floating.module.css'
import bar from '../meeting/MeetingTopBar.module.css'
import styles from './Engines.module.css'

/** The model that AfterWords runs itself: its download, a test of it, and its removal. */
export function LocalSetup() {
  const query = useSummaryModel()
  const model = query.data
  return (
    <div className={styles.setup}>
      <div className={styles.about}>
        <p>
          Writes the summary, decisions and action items on this PC, without an account or a key. A short meeting takes about
          a minute on a newer PC, and longer on an older one.
        </p>
        <p>
          Works best for short, clear meetings. In long ones it can miss decisions and action items, so read those through.
        </p>
      </div>
      {model ? (
        <Model model={model} />
      ) : query.isError ? (
        <ErrorState title="The model could not be checked" error={query.error} onRetry={() => void query.refetch()} />
      ) : (
        <Loading label="Checking the model" />
      )}
    </div>
  )
}

function Model({ model }: { model: SummaryModelStatus }) {
  const change = useChangeSummaryModel()
  const root = useRef<HTMLDivElement>(null)
  const shown = model.present ? 'here' : model.phase ? 'coming' : 'missing'
  const focused = useRef<HTMLElement | null>(null)
  // A button goes away when it was pressed or when the download ends: the focus goes to the one in its place.
  useEffect(() => {
    if (!focused.current || focused.current.isConnected) return
    focused.current = null
    if (document.activeElement === document.body) root.current?.querySelector('button')?.focus()
  })
  const run = (what: 'download' | 'stop' | 'remove') => {
    if (change.isPending) return
    change.mutate(what)
  }
  const failed = change.error ? errorText(change.error) : null

  return (
    <div
      className={styles.key}
      ref={root}
      onFocus={(e) => (focused.current = e.target)}
      onBlur={(e) => {
        if (e.target.isConnected) focused.current = null
      }}
    >
      {/* What changes each second is only on the screen. */}
      <p className="visually-hidden" role="status">
        {shown === 'here' ? 'The model is on this PC.' : shown === 'coming' ? downloadText(model, false) : ''}
      </p>
      {shown === 'coming' && (
        <>
          <ProgressBar
            value={model.done_bytes / model.size_bytes}
            label="Downloading the summary model"
            working={model.phase !== 'downloading'}
          />
          <p className={styles.status}>
            {downloadText(model)} Meanwhile you can use the app. If you close it, the download goes on the next time.
          </p>
          <div className={styles.actions}>
            <Button size="sm" variant="secondary" aria-disabled={change.isPending || undefined} onClick={() => run('stop')}>
              Stop
            </Button>
          </div>
        </>
      )}
      {shown === 'missing' && <Missing model={model} pending={change.isPending} failed={failed} onChange={run} />}
      {shown === 'here' && <Here model={model} pending={change.isPending} onRemove={() => run('remove')} />}
      {failed && shown !== 'missing' && (
        <p className={styles.error} role="alert">
          {failed}
        </p>
      )}
    </div>
  )
}

interface MissingProps {
  model: SummaryModelStatus
  pending: boolean
  failed: string | null
  onChange: (what: 'download' | 'remove') => void
}

function Missing({ model, pending, failed, onChange }: MissingProps) {
  const begun = model.done_bytes > 0
  // The button would only answer with the same problem.
  const problem = model.problem ?? failed ?? model.error
  return (
    <>
      {problem && (
        <p className={cx(styles.status, styles.statusFailed)} role="alert">
          {problem}
        </p>
      )}
      <div className={styles.actions}>
        {!model.problem && (
          <Button size="sm" variant="primary" aria-disabled={pending || undefined} onClick={() => onChange('download')}>
            {begun ? 'Go on with the download' : `Download (${gigabytes(model.size_bytes)})`}
          </Button>
        )}
        {begun && <Remove model={model} pending={pending} onRemove={() => onChange('remove')} />}
      </div>
      <p className={styles.status}>
        {begun ? `${downloadedGigabytes(model)} is here.` : 'One download, from Hugging Face. The speech model comes first, if it is not here yet.'} The model uses up to 12 GB of
        memory while it writes.
        {model.free_bytes != null && ` This disk has ${gigabytes(model.free_bytes)} free.`}
      </p>
    </>
  )
}

function Here({ model, pending, onRemove }: { model: SummaryModelStatus; pending: boolean; onRemove: () => void }) {
  const queryClient = useQueryClient()
  const [testing, setTesting] = useState(false)
  const [result, setResult] = useState<{ text: string; failed: boolean } | null>(null)
  const test = async () => {
    if (testing) return
    setTesting(true)
    setResult({ text: 'Testing. The model is loaded first, which can take some minutes.', failed: false })
    try {
      const { ok, reason, elapsed_ms } = await testEngine('local')
      setResult(
        ok
          ? { text: `Works (${(elapsed_ms / 1000).toFixed(1)} s).`, failed: false }
          : { text: `Did not work: ${reason ?? 'no reason was given.'}`, failed: true },
      )
    } catch (e) {
      setResult({ text: `The test could not run: ${errorText(e)}`, failed: true })
    } finally {
      setTesting(false)
      void queryClient.invalidateQueries({ queryKey: keys.engines })
    }
  }
  return (
    <div className={styles.actions}>
      <Button size="sm" variant="secondary" aria-disabled={testing || undefined} onClick={() => void test()}>
        {testing ? 'Testing…' : 'Test'}
      </Button>
      <Remove model={model} pending={pending || testing} onRemove={onRemove} />
      {!result && <p className={styles.status}>Test loads the model and asks it for one word.</p>}
      <p className={cx(styles.status, result?.failed && styles.statusFailed)} aria-live="polite">
        {result?.text ?? ''}
      </p>
    </div>
  )
}

function Remove({ model, pending, onRemove }: { model: SummaryModelStatus; pending: boolean; onRemove: () => void }) {
  const [asking, setAsking] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const anchor = useRef<HTMLDivElement>(null)
  const what = model.present ? 'Remove the model' : 'Remove what is here'
  return (
    <div className={floating.anchor} ref={anchor}>
      <Button
        ref={button}
        size="sm"
        variant="ghost"
        aria-haspopup="dialog"
        aria-expanded={asking}
        aria-disabled={pending || undefined}
        onClick={() => {
          if (!pending) setAsking(!asking)
        }}
      >
        {what}
      </Button>
      {asking && (
        <Popover label={`${what}?`} anchor={anchor} trigger={button} align="start" onClose={() => setAsking(false)}>
          <div className={bar.confirm}>
            <p className={bar.confirmTitle}>{what}?</p>
            <p className={bar.confirmText}>
              {model.present
                ? `Frees ${gigabytes(model.size_bytes)} on this disk. Your meetings and summaries stay. New summaries on this PC need the download again.`
                : 'The download then starts from the beginning.'}
            </p>
            <div className={bar.confirmActions}>
              <Button
                size="sm"
                variant="ghost"
                data-autofocus
                onClick={() => {
                  setAsking(false)
                  button.current?.focus()
                }}
              >
                Cancel
              </Button>
              <Button
                size="sm"
                variant="danger"
                onClick={() => {
                  setAsking(false)
                  button.current?.focus()
                  onRemove()
                }}
              >
                Remove
              </Button>
            </div>
          </div>
        </Popover>
      )}
    </div>
  )
}

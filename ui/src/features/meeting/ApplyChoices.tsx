import { useId, useRef, useState } from 'react'
import { errorText } from '../../api/errors'
import { useApplyChoices, useCompareInfo } from '../../api/queries'
import type { Comparison, Job, MeetingDetail } from '../../api/types'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Icon } from '../../components/Icon'
import { Popover } from '../../components/Popover'
import { acceptHost, hostKey, KEPT_UNTIL_NOW, mustAsk, storedHosts } from '../../lib/cloudHosts'
import { choicesCloudText, reasonText } from '../../lib/compare'
import { compareRun } from '../../lib/status'
import { saveTypedText, useCombinedDrafts } from './combinedDraftsContext'
import styles from './Compare.module.css'
import bar from './MeetingTopBar.module.css'
import { useNoteDrafts } from './noteDraftsContext'

const LABEL = 'Update combined summary with your choices'

interface Props {
  detail: MeetingDetail
  /** The latest comparison, whose draft is updated. */
  comparison: Comparison
  liveJob: Job | undefined
  /** Its questions open upwards, for a button low on the page. */
  above?: boolean
}

/**
 * Queues the update of the combined summary with the choices. The text goes to the engine again, so a
 * host not yet accepted is asked about first, as for a comparison.
 */
export function ApplyChoices({ detail, comparison, liveJob, above = false }: Props) {
  const { meeting } = detail
  const info = useCompareInfo(meeting.id, true)
  const apply = useApplyChoices(meeting.id, comparison.id)
  const notes = useNoteDrafts()
  const combined = useCombinedDrafts()
  const [askedHosts, setAskedHosts] = useState(storedHosts)
  const [asking, setAsking] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const reasonId = useId()

  const run = compareRun(meeting, liveJob)
  const working = run.kind === 'queued' || run.kind === 'running'
  const host = info.data ? hostKey(info.data) : null
  // Until the service has said, the update is taken to leave this PC, so it asks first.
  const cloud = !(info.data?.is_local ?? false)
  const runs = info.data?.engine ?? meeting.engine
  const acknowledged = !mustAsk(host, runs, askedHosts, detail.kept_engines)
  const reason = comparison.apply_choices_reason
  const blocked = reason != null || working || apply.isPending
  // The next step only once every disagreement is settled; before that, choosing is.
  const ready = !blocked && comparison.open_choices === 0

  const start = async () => {
    setAsking(false)
    trigger.current?.focus()
    const unsaved = await saveTypedText(notes, combined, meeting.id, comparison.id)
    if (unsaved) {
      setProblem(`${unsaved.what} not saved, so the update did not start: ${errorText(unsaved.error)}`)
      return
    }
    apply.mutate(undefined, { onError: (e) => setProblem(`The update did not start: ${errorText(e)}`) })
  }

  return (
    <div className={styles.apply}>
      <div className={floating.anchor} ref={anchor}>
        <Button
          ref={trigger}
          size="sm"
          variant={ready ? 'primary' : 'secondary'}
          aria-disabled={blocked ? true : undefined}
          aria-describedby={reason && !working ? reasonId : undefined}
          onClick={() => {
            if (blocked) return
            setProblem(null)
            if (cloud && !acknowledged) setAsking(true)
            else void start()
          }}
        >
          {LABEL}
        </Button>
        {asking && (
          <Popover
            label={LABEL}
            anchor={anchor}
            trigger={trigger}
            className={above ? styles.above : undefined}
            onClose={() => setAsking(false)}
          >
            <div className={bar.confirm}>
              <p className={bar.confirmTitle}>Update the combined summary?</p>
              <p className={styles.cloudNotice}>
                <Icon name="cloud" size={15} />
                <span>
                  {detail.kept_engines?.includes(runs) && `${KEPT_UNTIL_NOW} `}
                  {choicesCloudText(info.data ?? { destination: null })}
                </span>
              </p>
              <div className={bar.confirmActions}>
                <Button
                  size="sm"
                  variant="ghost"
                  data-autofocus
                  onClick={() => {
                    setAsking(false)
                    trigger.current?.focus()
                  }}
                >
                  Cancel
                </Button>
                <Button
                  size="sm"
                  variant="primary"
                  onClick={() => {
                    if (host) setAskedHosts(acceptHost(host))
                    void start()
                  }}
                >
                  Update
                </Button>
              </div>
            </div>
          </Popover>
        )}
      </div>
      {reason && !working && (
        <p id={reasonId} className={styles.muted}>
          {reasonText(reason)}
        </p>
      )}
      {problem && (
        <p className={styles.error} role="alert">
          {problem}
        </p>
      )}
    </div>
  )
}

import { use, useRef, useState } from 'react'
import { OpenSettingsContext } from '../../app/openSettings'
import { useMeetingUsage } from '../../api/queries'
import type { Summary } from '../../api/types'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Popover } from '../../components/Popover'
import { cx } from '../../lib/cx'
import { formatDate } from '../../lib/format'
import { costText, countedText, hasSound, leftOutText, shortCostText, soundText } from '../../lib/usage'
import bar from './MeetingTopBar.module.css'
import styles from './SummaryCost.module.css'
import { TriggerText } from './TriggerText'

/**
 * What the shown summary cost, on a button that opens the details. A version without a count of its own
 * (edited by hand, or from before the app counted) shows the meeting's; nothing shows when there is none.
 */
export function SummaryCost({ meetingId, summary }: { meetingId: number; summary: Summary }) {
  const usage = useMeetingUsage(meetingId).data
  const openSettings = use(OpenSettingsContext)
  const [open, setOpen] = useState(false)
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  if (!usage || usage.total.answers === 0) return null
  const own = usage.summaries.find((s) => s.summary_id === summary.id)
  const shown = own ?? usage.total
  const text = shortCostText(shown)
  const what = own ? 'This summary' : 'This meeting'
  const leftOut = leftOutText(shown)

  return (
    <div className={floating.anchor} ref={anchor}>
      <button
        ref={trigger}
        type="button"
        className={cx(bar.ghost, 'press')}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`${text}, cost of ${own ? 'this summary' : 'this meeting'}`}
        onClick={() => setOpen(!open)}
      >
        <TriggerText text={text} />
      </button>
      {open && (
        <Popover label="Cost" anchor={anchor} trigger={trigger} align="end" onClose={() => setOpen(false)} className={styles.panel}>
          <p className={styles.title} tabIndex={-1} data-autofocus>
            {what}
          </p>
          <dl className={styles.facts}>
            <dt>Cost</dt>
            <dd>{costText(shown)}</dd>
            <dt>Tokens sent</dt>
            <dd>{countedText(shown, shown.input_tokens)}</dd>
            <dt>Tokens written</dt>
            <dd>{countedText(shown, shown.output_tokens)}</dd>
            {own && (
              <>
                <dt>Model</dt>
                <dd>{summary.model}</dd>
              </>
            )}
            {hasSound(usage.total) && (
              <>
                <dt>Sound turned into text</dt>
                <dd>{soundText(usage.total)}</dd>
              </>
            )}
            {own && usage.total.answers > own.answers && (
              <>
                <dt>This meeting in all</dt>
                <dd>{shortCostText(usage.total)}</dd>
              </>
            )}
          </dl>
          {leftOut && <p className={styles.note}>{leftOut}</p>}
          {shown.estimated > 0 && (
            <p className={styles.note}>
              An estimate from the service’s public prices on {formatDate(new Date(`${usage.prices_checked}T00:00:00`))},
              before tax.
            </p>
          )}
          {shown.local === shown.answers && <p className={styles.note}>The engine runs on this PC, so no service charges for it.</p>}
          {shown.unpriced === shown.answers && <p className={styles.note}>AfterWords does not know what this service charges.</p>}
          <Button size="sm" variant="ghost" onClick={() => openSettings('usage')}>
            See all usage
          </Button>
        </Popover>
      )}
    </div>
  )
}

import { errorText } from '../../api/errors'
import { useEngines, useMeetingTypes, useRedoSummary } from '../../api/queries'
import type { Meeting } from '../../api/types'
import { Button } from '../../components/Button'
import { engineName, findEngine } from '../../lib/engines'
import styles from './OtherTypeNote.module.css'

/** Says that the summary was written before the meeting got its type, with a button to write it again. */
export function OtherTypeNote({ meeting }: { meeting: Meeting }) {
  const types = useMeetingTypes().data
  const engines = useEngines().data
  const redo = useRedoSummary(meeting.id)
  const label = (id: number | null | undefined) => types?.find((t) => t.id === id)?.label
  const written = label(meeting.summary_type_id)
  const wanted = label(meeting.type_id)
  if (!written || !wanted || written === wanted) return null
  return (
    <div className={styles.note}>
      <span>This summary was written as {written}.</span>
      <Button size="sm" onClick={() => redo.mutate({ engine: meeting.engine })} disabled={redo.isPending}>
        {redo.isPending ? 'Queuing…' : `Redo as ${wanted}`}
      </Button>
      {/* The button sends the text there, so it says where. */}
      <span className={styles.with}>with {engineName(meeting.engine, findEngine(engines, meeting.engine))}</span>
      {redo.error && (
        <span className={styles.error} role="alert">
          {errorText(redo.error)}
        </span>
      )}
    </div>
  )
}

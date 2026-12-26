import { useId, useState } from 'react'
import { errorText } from '../../api/errors'
import { useLogMeetingStandup, useMeetingStandup } from '../../api/queries'
import type { Meeting, StandupUpdate } from '../../api/types'
import { Button } from '../../components/Button'
import button from '../../components/Button.module.css'
import { Checkbox } from '../../components/Checkbox'
import { ErrorState, Loading } from '../../components/States'
import { cx } from '../../lib/cx'
import decisions from '../decisions/Decisions.module.css'
import { PART_WORDS, byPerson, updateKey } from './standupParts'
import styles from './Standups.module.css'

/** Each person's update in a standup meeting, added to the standup log only when the person says so. */
export function StandupBlock({ meeting, hasSummary }: { meeting: Meeting; hasSummary: boolean }) {
  const view = useMeetingStandup(meeting.id)
  const headingId = useId()

  return (
    <section className={decisions.section} aria-labelledby={headingId}>
      <div className={styles.head}>
        <h2 id={headingId} className={decisions.title}>
          Standup
        </h2>
        <a className={cx(button.button, button.secondary)} href="#/standups">
          Standup log
        </a>
      </div>
      {view.isPending && <Loading label="Loading the standup updates" />}
      {view.isError && <ErrorState title="The updates could not be loaded" error={view.error} onRetry={() => void view.refetch()} />}
      {view.data &&
        (view.data.found.length === 0 && view.data.logged.length === 0 ? (
          <p className={decisions.callout}>
            {hasSummary
              ? 'No updates were found. They are looked for when the summary is written: redo the summary to look again.'
              : "Each person's updates are listed here once the summary is written."}
          </p>
        ) : (
          <Choose
            key={`${view.data.found.map(updateKey).join('|')}#${view.data.logged.map(updateKey).join('|')}`}
            meetingId={meeting.id}
            language={meeting.text_language ?? null}
            found={view.data.found}
            logged={view.data.logged}
          />
        ))}
    </section>
  )
}

function Choose({ meetingId, language, found, logged }: { meetingId: number; language: string | null; found: StandupUpdate[]; logged: StandupUpdate[] }) {
  const save = useLogMeetingStandup(meetingId)
  // What was logged stays on the list even when a redone summary no longer finds it.
  const all = [...found, ...logged.filter((u) => !found.some((f) => updateKey(f) === updateKey(u)))]
  const inLog = new Set(logged.map(updateKey))
  const [picked, setPicked] = useState(() => new Set(logged.length > 0 ? inLog : all.map(updateKey)))
  const chosen = all.filter((u) => picked.has(updateKey(u)))
  const unchanged = chosen.length === logged.length && chosen.every((u) => inLog.has(updateKey(u)))

  const toggle = (key: string, on: boolean) => {
    const next = new Set(picked)
    if (on) next.add(key)
    else next.delete(key)
    setPicked(next)
  }

  return (
    <>
      <p className={styles.intro}>
        {logged.length > 0
          ? `${String(logged.length)} ${logged.length === 1 ? 'update is' : 'updates are'} in the standup log. Change the ticks to correct it.`
          : 'Untick what was misheard, then add the rest to the standup log.'}
      </p>
      <div className={styles.people}>
        {byPerson(all).map(([person, updates]) => (
          <fieldset key={person} className={styles.person}>
            <legend className={styles.personName}>{person}</legend>
            {updates.map((u) => (
              <Checkbox
                key={updateKey(u)}
                label={
                  <span>
                    {PART_WORDS[u.part]}: <span lang={language ?? undefined}>{u.text}</span>
                  </span>
                }
                checked={picked.has(updateKey(u))}
                onChange={(on) => toggle(updateKey(u), on)}
              />
            ))}
          </fieldset>
        ))}
      </div>
      <div className={styles.actions}>
        <Button variant="primary" disabled={unchanged || save.isPending} onClick={() => save.mutate(chosen)}>
          {logged.length > 0 ? 'Update the log' : `Add ${String(chosen.length)} to the standup log`}
        </Button>
        {save.isError && (
          <span className={decisions.error} role="alert">
            Not saved: {errorText(save.error)}
          </span>
        )}
      </div>
    </>
  )
}

import { useRef, useState, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useCalendar, useCalendarLink, useReadCalendar, useUpdateSettings } from '../../api/queries'
import type { Calendar, Settings } from '../../api/types'
import { Advanced } from '../../components/Advanced'
import { Button } from '../../components/Button'
import { Checkbox } from '../../components/Checkbox'
import { Field } from '../../components/Field'
import { ErrorState, Loading } from '../../components/States'
import { CALENDAR_GUIDES } from '../../lib/calendarGuides'
import { formatDateTime } from '../../lib/format'
import controls from '../../styles/controls.module.css'
import styles from './SettingsPage.module.css'

/** The connection to a calendar, by its private link. */
export function CalendarSettings({ settings }: { settings: Settings }) {
  const calendar = useCalendar()
  const title = useRef<HTMLHeadingElement>(null)
  // The form and the buttons take each other's place, and the focus must not go with them.
  const changed = () => title.current?.focus()
  return (
    <section id="calendar" className={styles.section} aria-labelledby="calendar-title">
      <h2 ref={title} id="calendar-title" className={styles.sectionTitle} tabIndex={-1}>
        Calendar
      </h2>
      <p className={styles.sectionText}>
        Shows your next meetings on the front page, and gives a recording the title of the meeting. AfterWords only reads the calendar and
        never changes it. Nothing is read until you connect one.
      </p>
      {calendar.isPending && <Loading label="Loading the calendar" />}
      {calendar.isError && !calendar.data && <ErrorState error={calendar.error} onRetry={() => void calendar.refetch()} />}
      {calendar.data && <Connection calendar={calendar.data} onChanged={changed} />}
      {calendar.data?.connected && <AskAtMeetings settings={settings} />}
    </section>
  )
}

/** For meetings in a room, which no program on this PC tells about. */
function AskAtMeetings({ settings }: { settings: Settings }) {
  const update = useUpdateSettings()
  const on = update.isPending ? (update.variables.ask_at_meetings ?? settings.ask_at_meetings) : settings.ask_at_meetings
  return (
    <div className={styles.form}>
      <Checkbox
        label="Ask to record when a meeting starts"
        hint="For meetings in a room. The same small window as for calls comes when a meeting starts and AfterWords notices no call, so also when you are late for one. It leaves after five minutes. Nothing is recorded without your yes."
        checked={on}
        onChange={(ask_at_meetings) => update.mutate({ ask_at_meetings })}
      />
      {update.error && (
        <p className={styles.error} role="alert">
          Not saved: {errorText(update.error)}
        </p>
      )}
    </div>
  )
}

/** Write-only: the link is sent once and never read back. */
function Connection({ calendar, onChanged }: { calendar: Calendar; onChanged: () => void }) {
  const [value, setValue] = useState('')
  const [error, setError] = useState<string | null>(null)
  const link = useCalendarLink()
  // reset() drops the mutation, and with it the link, from TanStack's cache; the error text is kept here.
  const send = (next: string | null) => {
    setError(null)
    link.mutate(next, {
      onSuccess: () => {
        setValue('')
        onChanged()
        link.reset()
      },
      onError: (e) => {
        setError(errorText(e))
        link.reset()
      },
    })
  }
  const submit = (event: SubmitEvent) => {
    event.preventDefault()
    if (value.trim() && !link.isPending) send(value.trim())
  }
  return (
    <>
      {calendar.connected ? (
        <Connected calendar={calendar} busy={link.isPending} onDisconnect={() => send(null)} />
      ) : (
        <form className={styles.form} onSubmit={submit}>
          <Field
            label="Private calendar link"
            hint="Works with Google, Outlook, iCloud, Nextcloud and other calendars. Anyone who has the link can read the calendar, so AfterWords keeps it in the password store of your PC."
          >
            {(id, describedBy) => (
              <div className={styles.fieldRow}>
                <input
                  id={id}
                  type="password"
                  className={controls.input}
                  aria-describedby={describedBy}
                  value={value}
                  placeholder="https://"
                  autoComplete="off"
                  spellCheck={false}
                  onChange={(e) => setValue(e.target.value)}
                />
                <Button type="submit" variant="primary" disabled={!value.trim()} busy={link.isPending}>
                  {link.isPending ? 'Connecting' : 'Connect'}
                </Button>
              </div>
            )}
          </Field>
        </form>
      )}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      {!calendar.connected && (
        <Advanced title="Where do I find the link?">
          {CALENDAR_GUIDES.map((guide) => (
            <div key={guide.name} className={styles.guide}>
              <h3 className={styles.guideTitle}>{guide.name}</h3>
              {guide.warning && <p className={styles.warning}>{guide.warning}</p>}
              <ol className={styles.steps}>
                {guide.steps.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
              {guide.note && <p className={styles.hint}>{guide.note}</p>}
            </div>
          ))}
        </Advanced>
      )}
    </>
  )
}

function Connected({ calendar, busy, onDisconnect }: { calendar: Calendar; busy: boolean; onDisconnect: () => void }) {
  const read = useReadCalendar()
  const when = calendar.read_at ? `Last read ${formatDateTime(new Date(calendar.read_at))}.` : 'Not read yet.'
  return (
    <div className={styles.form}>
      <p className={styles.connected}>{calendar.host ? `Connected to ${calendar.host}` : 'Connected'}</p>
      {calendar.problem && (
        <p className={styles.warning} role="alert">
          {calendar.problem}
        </p>
      )}
      <p className={styles.hint} role="status">
        {when} AfterWords reads it again every 15 minutes.
      </p>
      {read.error && (
        <p className={styles.error} role="alert">
          {errorText(read.error)}
        </p>
      )}
      <div className={styles.formActions}>
        <Button busy={read.isPending} onClick={() => read.mutate()}>
          {read.isPending ? 'Reading' : 'Read now'}
        </Button>
        <Button busy={busy} onClick={onDisconnect}>
          Disconnect
        </Button>
      </div>
    </div>
  )
}

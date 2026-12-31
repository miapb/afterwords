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

/** The connection to a calendar: by its private link, or with classic Outlook on this PC. */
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
  const send = (to: Parameters<typeof link.mutate>[0]) => {
    setError(null)
    link.mutate(to, {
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
    if (value.trim() && !link.isPending) send({ link: value.trim() })
  }
  return (
    <>
      {calendar.connected ? (
        <Connected calendar={calendar} busy={link.isPending} onDisconnect={() => send(null)} />
      ) : (
        <form className={styles.form} onSubmit={submit}>
          {calendar.outlook_here && (
            <div className={styles.outlook}>
              <Button aria-describedby="outlook-hint" busy={link.isPending} onClick={() => send('outlook')}>
                {link.isPending && link.variables === 'outlook' ? 'Connecting' : 'Connect Outlook'}
              </Button>
              <p id="outlook-hint" className={styles.hint}>
                Reads the calendar of classic Outlook on this PC while Outlook is open, with the names of who is invited. You need no link. It
                does not work with the new Outlook.
              </p>
            </div>
          )}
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
                  {link.isPending && link.variables !== 'outlook' ? 'Connecting' : 'Connect'}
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
  const where = calendar.outlook ? 'Outlook on this PC' : calendar.host
  return (
    <div className={styles.form}>
      <p className={styles.connected}>{where ? `Connected to ${where}` : 'Connected'}</p>
      {calendar.problem && (
        <p className={styles.warning} role="alert">
          {calendar.problem}
        </p>
      )}
      <p className={styles.hint} role="status">
        {when} AfterWords reads it again every 15 minutes{calendar.outlook && ', while Outlook is open'}.
      </p>
      {calendar.names_left_out && (
        <p className={styles.hint}>
          The names of who is invited are left out, because Outlook wants to ask you each time a program reads them. To try
          again, disconnect and connect Outlook again.
        </p>
      )}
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

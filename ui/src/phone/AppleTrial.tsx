import { useId } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { isTauri } from '@tauri-apps/api/core'
import { Button } from '../components/Button'
import { ProgressBar } from '../components/ProgressBar'
import styles from '../features/settings/SettingsPage.module.css'
import { PHONE_BASE_URL, phoneFetch } from './request'

interface Trial {
  state: string
  running: boolean
  done: number
  of: number
  result: boolean
}

const LOOK_MS = 2000
const KEY = ['apple-trial']
const WHY_NOT: Record<string, string> = {
  'too old': 'It needs iOS 26 or newer.',
  'unavailable(appleIntelligenceNotEnabled)': 'Turn on Apple Intelligence in the iPhone’s Settings first, then come back.',
  'unavailable(modelNotReady)': 'The iPhone is still downloading the model. Try again later, on Wi-Fi and with the charger in.',
  'unavailable(deviceNotEligible)': 'This iPhone does not have it.',
}

async function ask(method: string): Promise<Trial | null> {
  const answer = await phoneFetch(new Request(`${PHONE_BASE_URL}/apple-trial`, { method }))
  // A phone without the model shows nothing.
  if (answer.status === 404) return null
  if (!answer.ok) throw new Error('no answer')
  return (await answer.json()) as Trial
}

/** For a test app only (issue 744): is Apple's own model good enough for summaries? */
export function AppleTrial() {
  const title = useId()
  const { data: trial } = useQuery({ queryKey: KEY, queryFn: () => ask('GET'), refetchInterval: LOOK_MS, enabled: isTauri(), retry: false })
  const client = useQueryClient()
  const press = useMutation({ mutationFn: ask, onSuccess: (now) => client.setQueryData(KEY, now) })
  if (!trial) return null
  const ready = trial.state === 'available'
  return (
    <section className={styles.section} aria-labelledby={title}>
      <h3 id={title} className={styles.sectionTitle}>
        Test Apple’s free model
      </h3>
      <p className={styles.sectionText}>
        Your iPhone writes summaries of 11 made-up meetings. Your own meetings are not read, and nothing is sent. It can take half an
        hour: put the charger in and keep AfterWords open.
      </p>
      {!ready && <p role="status">{WHY_NOT[trial.state] ?? `It is not ready: ${trial.state}`}</p>}
      {trial.running && (
        <>
          <ProgressBar value={trial.of ? trial.done / trial.of : 0} label="Testing Apple’s model" working />
          <p>
            {trial.done} of {trial.of} summaries are written.
          </p>
        </>
      )}
      {press.isError && <p role="alert">That did not work. Try again.</p>}
      {trial.running ? (
        <Button variant="secondary" onClick={() => press.mutate('DELETE')}>
          Stop the test
        </Button>
      ) : (
        ready && (
          <Button variant={trial.result ? 'secondary' : 'primary'} onClick={() => press.mutate('POST')}>
            {trial.result ? 'Start again' : 'Start the test'}
          </Button>
        )
      )}
      {trial.result && <Button variant="primary" onClick={() => press.mutate('PUT')}>Share the result</Button>}
    </section>
  )
}

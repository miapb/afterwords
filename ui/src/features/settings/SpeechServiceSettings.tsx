import { useId, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { errorText } from '../../api/errors'
import { removeSpeechKey, saveSpeechKey, storeSpeechService, useChooseTranscription, useSpeechService } from '../../api/queries'
import type { SpeechService } from '../../api/types'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { ErrorState, Loading } from '../../components/States'
import { cx } from '../../lib/cx'
import { SONIOX_GUIDE } from '../../lib/services'
import { keyStore } from '../../lib/system'
import { moneyText } from '../../lib/usage'
import controls from '../../styles/controls.module.css'
import { KeyField } from '../engines/KeyField'
import { ServiceGuide } from '../engines/ServiceGuide'
import page from './SettingsPage.module.css'
import styles from './SpeechServiceSettings.module.css'

/** This PC, or a service on the internet that gets the sound: the one setting that lets sound leave the PC. */
export function SpeechServiceSettings() {
  const service = useSpeechService()
  if (service.isPending) return <Loading label="Loading transcription" />
  if (service.isError) return <ErrorState error={service.error} onRetry={() => void service.refetch()} />
  return <Choice service={service.data} />
}

function Choice({ service }: { service: SpeechService }) {
  const queryClient = useQueryClient()
  const choose = useChooseTranscription()
  const name = useId()
  // Picked, but not in use: it still needs a key, or the yes.
  const [picked, setPicked] = useState(false)
  const [asking, setAsking] = useState(false)
  const [said, setSaid] = useState('')
  const shown = service.chosen || picked

  const pickService = () => {
    setSaid('')
    choose.reset()
    if (service.chosen) return
    setPicked(true)
    if (service.key_set) setAsking(true)
  }
  const pickThisPc = () => {
    setPicked(false)
    setSaid('')
    choose.reset()
    if (service.chosen) choose.mutate('this_pc')
  }
  const cancel = () => {
    setAsking(false)
    setPicked(false)
    choose.reset()
  }
  const agree = () =>
    choose.mutate(service.name, {
      onSuccess: () => {
        setAsking(false)
        setPicked(false)
      },
    })
  const save = async (key: string) => {
    const saved = await saveSpeechKey(key)
    storeSpeechService(queryClient, saved.service)
    setSaid(
      saved.checked ? 'Key saved.' : `Key saved, but ${service.display_name} could not be asked whether it is right. Check the network.`,
    )
    if (!saved.service.chosen) setAsking(true)
  }

  return (
    <div className={styles.choice}>
      <fieldset className={styles.options}>
        <legend className={styles.legend}>Where speech becomes text</legend>
        <label className={styles.option}>
          <input type="radio" className={controls.radio} name={name} checked={!shown} disabled={choose.isPending} onChange={pickThisPc} />
          <span>
            This PC
            <span className={styles.about}>Free, and the sound never leaves this PC. A slow PC needs more time.</span>
          </span>
        </label>
        <label className={styles.option}>
          <input type="radio" className={controls.radio} name={name} checked={shown} disabled={choose.isPending} onChange={pickService} />
          <span>
            {service.display_name}, a service on the internet
            <span className={styles.about}>
              The sound is sent there after each meeting. Costs about {moneyText(service.usd_per_hour)} for an hour of sound, and you need
              your own key.
            </span>
          </span>
        </label>
      </fieldset>
      {!asking && choose.error && (
        <p className={page.error} role="alert">
          Not changed: {errorText(choose.error)}
        </p>
      )}
      {shown && (
        <>
          {service.problem && <p className={page.warning}>{service.problem}</p>}
          <ServiceGuide key={String(service.key_set)} guide={SONIOX_GUIDE} open={!service.key_set} />
          <KeyField
            saved={service.key_set ? 'A key is saved.' : null}
            hint={`Kept in ${keyStore()} and sent only to ${service.host}.`}
            removeText="Recordings become text on this PC again."
            announce={(text, _failed, quiet) => {
              if (!quiet) setSaid(text)
            }}
            onSave={save}
            onRemove={async () => {
              storeSpeechService(queryClient, await removeSpeechKey())
              setPicked(false)
            }}
          />
          {!service.chosen && service.key_set && (
            <div>
              <Button size="sm" variant="primary" onClick={() => setAsking(true)}>
                Use {service.display_name}
              </Button>
            </div>
          )}
        </>
      )}
      {service.sound_left && (
        <p className={page.hint}>
          {service.display_name} still has sound or text of a meeting. The app deletes it there as soon as it can, while it is open.
          If you changed or removed the key, the app keeps the old one until then.
        </p>
      )}
      <p className={cx(page.hint, !said && 'visually-hidden')} role="status">
        {said}
      </p>
      <Dialog
        open={asking}
        title={`Send the sound of your meetings to ${service.display_name}?`}
        onClose={cancel}
        actions={
          <>
            <Button variant="ghost" onClick={cancel}>
              Keep it on this PC
            </Button>
            <Button variant="primary" busy={choose.isPending} onClick={agree}>
              Send to {service.display_name}
            </Button>
          </>
        }
      >
        <div className={styles.question}>
          <p>
            From now on, the parts of each recording in which somebody speaks go to {service.host} after the meeting, with your word
            list and the languages you usually speak. That includes meetings that wait for their transcript now.
          </p>
          <p>
            The app deletes the sound and the text there as soon as it has the text. What {service.display_name} does with them until
            then is set by its own terms.
          </p>
          <p>
            Tell the others before you record. The notice to copy for them will name {service.display_name}. At work, check what your
            employer allows.
          </p>
          <p>The text comes after the meeting, not while you record.</p>
        </div>
        {choose.error && (
          <p className={page.error} role="alert">
            Not changed: {errorText(choose.error)}
          </p>
        )}
      </Dialog>
    </div>
  )
}

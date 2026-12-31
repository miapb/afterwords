import { errorText } from '../api/errors'
import { useDevices, type Live } from '../api/queries'
import { Button } from '../components/Button'
import { Dialog } from '../components/Dialog'

interface Props {
  live: Live
  /** Why the start failed; null when it was not tried. */
  error: unknown
  onClose: () => void
}

/** Why nothing records after the button was pressed, on whatever page the person is. */
export function CannotRecord({ live, error, onClose }: Props) {
  const devices = useDevices().data
  const reason =
    error != null
      ? errorText(error)
      : live.link !== 'fresh'
        ? 'AfterWords is still getting ready. Try again in a moment. If it stays like this, close the app and open it again.'
        : devices?.available === false
          ? (devices.reason ?? 'The microphone is not available.')
          : 'Finish or skip the setup first.'
  return (
    <Dialog
      open
      title="Not recording"
      onClose={onClose}
      actions={
        <Button variant="primary" onClick={onClose}>
          OK
        </Button>
      }
    >
      <p role="alert">{reason}</p>
    </Dialog>
  )
}

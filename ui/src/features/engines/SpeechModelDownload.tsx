import { useId } from 'react'
import { errorText } from '../../api/errors'
import { useDownloadSpeechModel, useSpeakersStatus, useSpeechModel } from '../../api/queries'
import type { SetupStatus } from '../../api/types'
import { Button } from '../../components/Button'
import { Icon } from '../../components/Icon'
import { ProgressBar } from '../../components/ProgressBar'
import { speakerDownloadMb } from '../../lib/speakers'
import { speechDownloadNote } from '../../lib/speechModel'
import { isPhone } from '../../lib/system'
import { downloadedText } from '../../lib/status'
import styles from './FirstRun.module.css'

/** Downloads the speech model while the engine is set up, so the first meeting need not wait for it. */
export function SpeechModelDownload({ setup }: { setup: SetupStatus }) {
  const id = useId()
  // An older service has neither the field nor the download.
  const known = setup.speech_model as SetupStatus['speech_model'] | undefined
  const model = useSpeechModel(known !== undefined).data ?? known
  const download = useDownloadSpeechModel()
  const speakerMb = speakerDownloadMb(useSpeakersStatus().data)
  if (!model) return null
  const problem = download.error ? errorText(download.error) : model.error
  const bytes = downloadedText(model.progress ?? null, model.download_bytes)
  return (
    <section className={styles.setup} aria-labelledby={id}>
      <h2 id={id} className={styles.setupTitle}>
        Speech model
      </h2>
      {model.present ? (
        <p className={styles.ready} role="status">
          <Icon name="check" size={15} />
          The speech model is on this PC.
        </p>
      ) : (
        <>
          <p className={styles.speechText}>{speechDownloadNote({ ...setup, speech_model: model })}</p>
          {model.downloading ? (
            <div className={styles.download}>
              <ProgressBar value={model.progress ?? 0} label="Downloading the speech model" working={model.progress == null} />
              <p className={styles.downloadText}>
                {bytes ? `Downloading, ${bytes}.` : 'Downloading…'}{' '}
                {isPhone() ? 'Keep AfterWords open until it is done.' : 'You can go on with the setup meanwhile.'}
              </p>
            </div>
          ) : (
            <div className={styles.download}>
              {problem && (
                <p className={styles.error} role="alert">
                  Not downloaded: {problem}
                </p>
              )}
              <div className={styles.downloadStart}>
                <Button size="sm" variant="secondary" disabled={download.isPending} onClick={() => download.mutate()}>
                  {problem ? 'Try again' : 'Download now'}
                </Button>
                <span className={styles.downloadText}>
                  {isPhone() ? 'Your recordings wait for it.' : 'Otherwise it is downloaded when the first meeting is transcribed.'}
                </span>
              </div>
            </div>
          )}
        </>
      )}
      {speakerMb && !isPhone() && (
        <p className={styles.speechText}>
          To show who says what, a speaker model (about {speakerMb} MB, from Hugging Face) is downloaded with your first meeting. The audio stays on
          this PC.
        </p>
      )}
    </section>
  )
}

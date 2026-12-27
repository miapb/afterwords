import { useEffect, useState } from 'react'
import { useSetup } from '../../api/queries'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { MarkdownView } from '../../components/Markdown'
import { cx } from '../../lib/cx'
import { isTestVersion, readNotesSeen, RELEASES, releasesSince, storeNotesSeen, type Release } from '../../lib/releaseNotes'
import { canUpdate } from '../../shell/shell'
import styles from './ReleaseNotes.module.css'

const dateFormat = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'long', year: 'numeric' })

interface Props {
  open: boolean
  title: string
  releases: readonly Release[]
  onClose: () => void
}

export function ReleaseNotesDialog({ open, title, releases, onClose }: Props) {
  return (
    <Dialog
      open={open}
      title={title}
      onClose={onClose}
      size="reading"
      actions={
        <Button variant="primary" onClick={onClose}>
          Close
        </Button>
      }
    >
      {open && <Notes releases={releases} />}
    </Dialog>
  )
}

/** Takes focus when the dialog opens, so the arrow keys scroll it. */
function Notes({ releases }: { releases: readonly Release[] }) {
  // A frame around the text the moment it opens looks like a fault; it shows once focus comes back to it.
  const [opening, setOpening] = useState(true)
  return (
    <div
      className={cx(styles.notes, opening && styles.opening)}
      role="region"
      aria-label="Changes"
      tabIndex={0}
      onBlur={() => setOpening(false)}
    >
      {releases.map((release) => (
        <section key={release.version} className={styles.release}>
          <h3 className={styles.version}>
            Version {release.version}
            {isTestVersion(release.version) && ' (test version)'}
            {release.date && <span className={styles.date}> {dateFormat.format(release.date)}</span>}
          </h3>
          <MarkdownView text={release.notes} />
        </section>
      ))}
    </div>
  )
}

/** Only the desktop app is updated; a browser tab has no version of its own. */
export function WhatsNew() {
  return canUpdate() ? <NewSinceUpdate /> : null
}

/** Shows what is new the first time the app opens after an update, until it is closed. */
function NewSinceUpdate() {
  const setupDone = useSetup().data?.setup_done
  const [seen, setSeen] = useState(readNotesSeen)
  const newest = RELEASES[0]?.version ?? null
  // Not set up, and no version seen before: it was just installed, and nothing is new.
  if (setupDone === false && seen === null && newest !== null) setSeen(newest)
  useEffect(() => {
    if (seen !== null) storeNotesSeen(seen)
  }, [seen])
  const news = releasesSince(RELEASES, seen)
  const open = setupDone !== undefined && news.length > 0
  return <ReleaseNotesDialog open={open} title="What’s new in AfterWords" releases={news} onClose={() => setSeen(newest)} />
}

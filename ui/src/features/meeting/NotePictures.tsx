import { useState } from 'react'
import { errorText } from '../../api/errors'
import { usePictureActions, usePictures, usePictureUrl } from '../../api/queries'
import type { Picture } from '../../api/types'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { Icon } from '../../components/Icon'
import { NotLoaded } from '../../components/NotLoaded'
import { cx } from '../../lib/cx'
import styles from './NotePictures.module.css'

type Actions = ReturnType<typeof usePictureActions>

/** The pictures of a meeting's notes under the text: added by paste, opened by a click. */
export function NotePictures({ meetingId, actions, focusText }: { meetingId: number; actions: Actions; focusText: () => void }) {
  const query = usePictures(meetingId)
  const pictures = query.data ?? []
  const [openId, setOpenId] = useState<number | null>(null)
  const { add, remove } = actions
  const open = pictures.find((p) => p.id === openId)
  const position = open ? pictures.indexOf(open) + 1 : 0
  const error = add.error ?? remove.error

  return (
    <div className={styles.pictures}>
      {pictures.length > 0 && (
        <ul className={styles.list} aria-label="Pictures">
          {pictures.map((picture, i) => (
            <li key={picture.id} className={styles.item}>
              <Thumbnail meetingId={meetingId} picture={picture} name={`Picture ${i + 1}`} onOpen={() => setOpenId(picture.id)} />
              <button
                type="button"
                className={styles.remove}
                aria-label={`Delete picture ${i + 1}`}
                title="Delete the picture"
                disabled={remove.isPending}
                onClick={() => remove.mutate(picture.id)}
              >
                <Icon name="close" size={14} />
              </button>
            </li>
          ))}
        </ul>
      )}
      <NotLoaded what="The pictures" query={query} focusNext={focusText} />
      {add.isPending && (
        <span className={styles.status} role="status">
          Adding the picture…
        </span>
      )}
      {error != null && !add.isPending && (
        <p className={styles.error} role="alert">
          {errorText(error)}
        </p>
      )}
      <Dialog
        open={open != null}
        title={`Picture ${position}`}
        size="wide"
        onClose={() => setOpenId(null)}
        actions={
          <>
            <Button
              variant="ghost"
              icon="trash"
              disabled={remove.isPending}
              onClick={() => {
                if (open) remove.mutate(open.id, { onSuccess: () => setOpenId(null) })
              }}
            >
              Delete the picture
            </Button>
            <Button onClick={() => setOpenId(null)}>Close</Button>
          </>
        }
      >
        {open && <Full meetingId={meetingId} picture={open} name={`Picture ${position}`} />}
      </Dialog>
    </div>
  )
}

interface ShownProps {
  meetingId: number
  picture: Picture
  name: string
}

function Thumbnail({ meetingId, picture, name, onOpen }: ShownProps & { onOpen: () => void }) {
  const { data: url, errorUpdateCount } = usePictureUrl(meetingId, picture.id)
  const failed = url === undefined && errorUpdateCount > 0
  // Opened, there is room for "Try again".
  return (
    <button type="button" className={cx(styles.thumb, 'press')} aria-label={failed ? `${name}, not loaded, open` : `${name}, open`} onClick={onOpen}>
      {url ? <img src={url} alt="" /> : failed && <span className={styles.failed}>Not loaded</span>}
    </button>
  )
}

/** The picture itself has nothing to press. */
const focusClose = () => [...document.querySelectorAll<HTMLElement>('dialog[open] button')].at(-1)?.focus()

function Full({ meetingId, picture, name }: ShownProps) {
  const query = usePictureUrl(meetingId, picture.id)
  if (query.data) return <img className={styles.full} src={query.data} alt={name} />
  return <NotLoaded what={name} query={query} focusNext={focusClose} />
}

import { useState, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useCreateTag, useDeleteTag, useTags, useUpdateTag } from '../../api/queries'
import type { Tag } from '../../api/types'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { ErrorState, Loading } from '../../components/States'
import { useSavedFlash } from '../../lib/useSavedFlash'
import controls from '../../styles/controls.module.css'
import { SavedStatus } from './SavedStatus'
import styles from './SettingsPage.module.css'

export function TagsSettings() {
  const tags = useTags()
  const update = useUpdateTag()
  const saved = useSavedFlash()
  return (
    <section id="tags" className={styles.section} aria-labelledby="tags-title">
      <div className={styles.sectionHead}>
        <h2 id="tags-title" className={styles.sectionTitle} tabIndex={-1}>
          Tags
        </h2>
        <SavedStatus saved={saved.visible} error={update.error} />
      </div>
      <p className={styles.sectionText}>
        A deleted tag is removed from its meetings.
      </p>
      {tags.isPending && <Loading label="Loading tags" />}
      {tags.isError && <ErrorState error={tags.error} onRetry={() => void tags.refetch()} />}
      {tags.data && tags.data.length > 0 && (
        <ul className={styles.tagRows}>
          {tags.data.map((tag) => (
            <li key={tag.id}>
              <TagRow
                tag={tag}
                rename={(name, onError) => update.mutate({ id: tag.id, name }, { onSuccess: saved.show, onError })}
              />
            </li>
          ))}
        </ul>
      )}
      {tags.data?.length === 0 && <p className={styles.hint}>No tags yet.</p>}
      <NewTag />
    </section>
  )
}

function NewTag() {
  const [name, setName] = useState('')
  const create = useCreateTag()

  const submit = (event: SubmitEvent) => {
    event.preventDefault()
    if (!name.trim()) return
    create.mutate({ name: name.trim(), color: null }, { onSuccess: () => setName('') })
  }

  return (
    <form className={styles.newTag} onSubmit={submit}>
      <input
        className={controls.input}
        aria-label="New tag name"
        placeholder="New tag"
        value={name}
        maxLength={50}
        onChange={(e) => setName(e.target.value)}
      />
      <Button type="submit" size="sm" variant="secondary" disabled={!name.trim() || create.isPending}>
        Add tag
      </Button>
      {create.error && (
        <span className={styles.error} role="alert">
          {errorText(create.error)}
        </span>
      )}
    </form>
  )
}

function TagRow({ tag, rename }: { tag: Tag; rename: (name: string, onError: () => void) => void }) {
  const [name, setName] = useState(tag.name)
  const [confirm, setConfirm] = useState(false)
  const remove = useDeleteTag()

  const close = () => {
    setConfirm(false)
    // A reason that was read goes. One that is still to come is shown when the question is opened again.
    if (!remove.isPending) remove.reset()
  }

  const saveName = () => {
    const typed = name.trim()
    if (!typed) setName(tag.name)
    // A refused name gives way to the one the tag still has.
    else if (typed !== tag.name) rename(typed, () => setName(tag.name))
  }

  return (
    <div className={styles.tagRow}>
      <input
        className={controls.input}
        aria-label={`Name of tag ${tag.name}`}
        value={name}
        maxLength={50}
        onChange={(e) => setName(e.target.value)}
        onBlur={saveName}
        onKeyDown={(e) => {
          // Leaving the field saves, so Enter does not save the same name twice.
          if (e.key === 'Enter') e.currentTarget.blur()
        }}
      />
      <span className={`${styles.tagCount} num`}>
        {tag.meeting_count} {tag.meeting_count === 1 ? 'meeting' : 'meetings'}
      </span>
      <Button icon="trash" size="sm" variant="ghost" onClick={() => setConfirm(true)} aria-label={`Delete the tag ${tag.name}`}>
        Delete
      </Button>
      <Dialog
        open={confirm}
        title={`Delete the tag “${tag.name}”?`}
        onClose={close}
        actions={
          <>
            <Button variant="ghost" onClick={close} autoFocus>
              Cancel
            </Button>
            <Button
              variant="danger"
              disabled={remove.isPending}
              onClick={() => remove.mutate(tag.id, { onSuccess: () => setConfirm(false) })}
            >
              Delete tag
            </Button>
          </>
        }
      >
        <p>
          It is removed from {tag.meeting_count} {tag.meeting_count === 1 ? 'meeting' : 'meetings'}. The meetings
          themselves are kept.
        </p>
        {remove.error && (
          <p className={styles.error} role="alert">
            Not deleted: {errorText(remove.error)}
          </p>
        )}
      </Dialog>
    </div>
  )
}

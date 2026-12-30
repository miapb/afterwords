import { useCallback, useId, useRef, useState, type CSSProperties, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useCreateTag, useMeetingTag, useTags } from '../../api/queries'
import type { Meeting } from '../../api/types'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Icon } from '../../components/Icon'
import { NotLoaded } from '../../components/NotLoaded'
import { Popover } from '../../components/Popover'
import { cx } from '../../lib/cx'
import { tagColor } from '../../lib/tagColor'
import controls from '../../styles/controls.module.css'
import styles from './TagPicker.module.css'

/** The meeting's tags as pills, with a plus button that opens a popover to find, tick or create tags. */
export function TagPicker({ meeting }: { meeting: Meeting }) {
  const [open, setOpen] = useState(false)
  const assign = useMeetingTag(meeting.id)
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const tagged = meeting.tags.length > 0

  return (
    <div className={cx(floating.anchor, styles.picker)} ref={anchor}>
      {tagged && (
        <ul className={styles.pills} aria-label="Tags">
          {meeting.tags.map((tag, i) => (
            <li key={tag.id} className={styles.pill} title={tag.name} style={{ '--tag': tagColor(tag) } as CSSProperties}>
              <span className={styles.pillName}>{tag.name}</span>
              <button
                type="button"
                className={cx(styles.remove, controls.target)}
                aria-label={`Remove tag ${tag.name}`}
                // Not disabled, which would drop the focus this button was just given.
                aria-disabled={assign.isPending || undefined}
                onClick={(e) => {
                  if (assign.isPending) return
                  assign.mutate({ tagId: tag.id, assigned: false })
                  // This button goes with its tag: the keyboard goes on to the next one, or to the plus.
                  const pills = e.currentTarget.closest('ul')?.querySelectorAll('button')
                  ;(pills?.[i + 1] ?? trigger.current)?.focus()
                }}
              >
                <Icon name="close" size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}
      <button
        ref={trigger}
        type="button"
        className={cx(tagged ? styles.add : styles.addPill, 'press')}
        aria-label={tagged ? `Tags: ${meeting.tags.map((t) => t.name).join(', ')}` : 'Add tags'}
        title={tagged ? 'Change tags' : undefined}
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen(!open)}
      >
        <Icon name="plus" size={12} />
        {!tagged && <span>Add tags</span>}
      </button>
      {open && (
        <Popover label="Tags for this meeting" anchor={anchor} trigger={trigger} onClose={() => setOpen(false)}>
          <TagForm meeting={meeting} />
        </Popover>
      )}
    </div>
  )
}

function TagForm({ meeting }: { meeting: Meeting }) {
  const tags = useTags()
  const assign = useMeetingTag(meeting.id)
  const create = useCreateTag()
  const [query, setQuery] = useState('')
  const inputId = useId()
  const focusInput = useCallback(() => document.getElementById(inputId)?.focus(), [inputId])
  const assigned = new Set(meeting.tags.map((t) => t.id))
  const name = query.trim()
  const shown = (tags.data ?? []).filter((t) => t.name.toLowerCase().includes(name.toLowerCase()))
  const exists = (tags.data ?? []).some((t) => t.name.toLowerCase() === name.toLowerCase())

  const createTag = () => {
    if (!name || exists) return
    create.mutate(
      { name, color: null },
      {
        onSuccess: (tag) => {
          assign.mutate({ tagId: tag.id, assigned: true })
          setQuery('')
        },
      },
    )
  }
  const submit = (event: SubmitEvent) => {
    event.preventDefault()
    createTag()
  }

  return (
    <div className={styles.form}>
      <form onSubmit={submit}>
        <label htmlFor={inputId} className="visually-hidden">
          Find or create a tag
        </label>
        <input
          id={inputId}
          className={controls.input}
          placeholder="Find or create a tag"
          value={query}
          // Words that find a tag are only a search; others are a new tag's name.
          data-unsaved={name && (shown.length === 0 || create.isPending) ? '' : undefined}
          maxLength={50}
          data-autofocus
          onChange={(e) => setQuery(e.target.value)}
        />
      </form>
      <NotLoaded what="The tags" query={tags} focusNext={focusInput} />
      <ul className={styles.options}>
        {shown.map((tag) => (
          <li key={tag.id}>
            <label className={styles.option}>
              <input
                type="checkbox"
                className={controls.check}
                checked={assigned.has(tag.id)}
                onChange={(e) => assign.mutate({ tagId: tag.id, assigned: e.target.checked })}
              />
              <span className={styles.optionName}>{tag.name}</span>
            </label>
          </li>
        ))}
        {tags.data && shown.length === 0 && !name && <li className={styles.empty}>No tags yet. Type a name to create one.</li>}
      </ul>
      {name && !exists && (
        <Button size="sm" variant="accent" className={styles.create} disabled={create.isPending} onClick={createTag}>
          Create “{name}”
        </Button>
      )}
      {(assign.error ?? create.error) && (
        <p className={styles.error} role="alert">
          {assign.error ? 'The tag was not changed: ' : 'The tag was not created: '}
          {errorText(assign.error ?? create.error)}
        </p>
      )}
    </div>
  )
}

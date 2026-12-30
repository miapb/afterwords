import { useEffect, useId, useRef, useState, type DragEvent, type Ref, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useOtherNotes, type OtherNoteInput } from '../../api/queries'
import type { Job, MeetingDetail, OtherNote } from '../../api/types'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Popover } from '../../components/Popover'
import { isOwnName, MAX_AUTHOR_CHARS, MAX_NOTE_CHARS, MAX_OTHER_NOTES, otherNoteId } from '../../lib/compare'
import { cx } from '../../lib/cx'
import controls from '../../styles/controls.module.css'
import styles from './Compare.module.css'
import { CompareControls } from './CompareControls'
import bar from './MeetingTopBar.module.css'
import { quickCompares } from './quickCompares'

// A character takes at most 4 bytes in UTF-8, so a bigger file cannot fit and is not read at all.
const MAX_FILE_BYTES = MAX_NOTE_CHARS * 4
const COLLAPSED_LINES = 6
const COLLAPSED_CHARS = 480

const count = (n: number) => n.toLocaleString('en-GB')

interface Props {
  detail: MeetingDetail
  liveJob: Job | undefined
  /** Counts up each time a button elsewhere asks for the form. One that is open keeps what is in it. */
  addAsked: number
  ref?: Ref<HTMLElement>
}

export function OtherNotesSection({ detail, liveJob, addAsked, ref }: Props) {
  const meetingId = detail.meeting.id
  const notes = detail.other_notes ?? []
  // A meeting made to compare notes in has nothing else to do first, so the form is open until
  // there are two sets to compare.
  const pasteFirst = quickCompares.has(meetingId)
  const [chosen, setAdding] = useState<boolean | null>(addAsked > 0 ? true : null)
  const [answered, setAnswered] = useState(addAsked)
  if (answered !== addAsked) {
    setAnswered(addAsked)
    setAdding(true)
  }
  const adding = chosen ?? (pasteFirst && notes.length < 2)
  const { add } = useOtherNotes(meetingId)
  const headingId = useId()
  const addButton = useRef<HTMLButtonElement>(null)
  const saved = useRef(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const full = notes.length >= MAX_OTHER_NOTES
  useEffect(() => {
    if (addAsked > 0) heading.current?.parentElement?.querySelector<HTMLElement>('form input')?.focus()
  }, [addAsked])

  return (
    <section ref={ref} className={styles.section} aria-labelledby={headingId}>
      <h2 ref={heading} id={headingId} className={styles.sectionTitle} tabIndex={-1}>
        Notes from others
      </h2>
      {notes.length === 0 && !adding && (
        <p className={styles.empty}>
          Add the notes someone else took in this meeting. Compare then shows where they and your notes differ, and
          writes a combined summary that appears here.
        </p>
      )}
      {notes.length > 0 && (
        <ul className={styles.notes}>
          {notes.map((note) => (
            <li key={note.id} id={otherNoteId(note.id)} className={styles.noteItem}>
              <OtherNoteView meetingId={meetingId} note={note} onDeleted={() => heading.current?.focus()} />
            </li>
          ))}
        </ul>
      )}
      {adding && (
        <NoteForm
          key={pasteFirst ? notes.length : undefined}
          title={pasteFirst ? `Notes from person ${notes.length + 1}` : 'Add notes'}
          submitLabel="Add notes"
          onSave={async (input) => {
            const note = await add.mutateAsync(input)
            saved.current = true
            return note
          }}
          onDone={() => {
            // notes is still the count before this save: the refetch has not come back yet.
            const another = saved.current && pasteFirst && notes.length === 0
            saved.current = false
            setAdding(another ? null : false)
            // The button comes back on the next render.
            if (!another) window.setTimeout(() => addButton.current?.focus(), 0)
          }}
        />
      )}
      <CompareControls
        detail={detail}
        liveJob={liveJob}
        addButton={
          adding ? null : (
            <Button ref={addButton} variant={notes.length > 0 ? 'secondary' : 'primary'} disabled={full} onClick={() => setAdding(true)}>
              Add notes
            </Button>
          )
        }
      />
      {full && <p className={styles.muted}>A meeting holds at most {MAX_OTHER_NOTES} added notes.</p>}
    </section>
  )
}

function isLong(text: string): boolean {
  return text.length > COLLAPSED_CHARS || text.split('\n').length > COLLAPSED_LINES
}

function OtherNoteView({ meetingId, note, onDeleted }: { meetingId: number; note: OtherNote; onDeleted: () => void }) {
  const { update, remove } = useOtherNotes(meetingId)
  const [editing, setEditing] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const anchor = useRef<HTMLDivElement>(null)
  const deleteButton = useRef<HTMLButtonElement>(null)
  const editButton = useRef<HTMLButtonElement>(null)
  const textId = useId()
  const long = isLong(note.body_markdown)

  if (editing) {
    return (
      <NoteForm
        title={`Edit the notes from ${note.author}`}
        submitLabel="Save"
        initial={note}
        onSave={(input) => update.mutateAsync({ noteId: note.id, ...input })}
        onDone={() => {
          setEditing(false)
          window.setTimeout(() => editButton.current?.focus(), 0)
        }}
      />
    )
  }

  return (
    <article className={styles.note} aria-label={`Notes from ${note.author}`}>
      <div className={styles.noteHead}>
        <h3 className={styles.author}>{note.author}</h3>
        <div className={styles.noteActions}>
          <Button icon="edit" ref={editButton} size="sm" variant="ghost" aria-label={`Edit the notes from ${note.author}`} onClick={() => setEditing(true)}>
            Edit
          </Button>
          <div className={floating.anchor} ref={anchor}>
            <Button
              icon="trash"
              ref={deleteButton}
              size="sm"
              variant="ghost"
              aria-label={`Delete the notes from ${note.author}`}
              aria-haspopup="dialog"
              aria-expanded={confirming}
              onClick={() => setConfirming(!confirming)}
            >
              Delete
            </Button>
            {confirming && (
              <Popover label="Delete these notes?" anchor={anchor} trigger={deleteButton} align="end" onClose={() => setConfirming(false)}>
                <div className={bar.confirm}>
                  <p className={bar.confirmTitle}>Delete the notes from {note.author}?</p>
                  <p className={bar.confirmText}>Comparisons made with them keep their text.</p>
                  {remove.error && (
                    <p className={styles.error} role="alert">
                      Not deleted: {errorText(remove.error)}
                    </p>
                  )}
                  <div className={bar.confirmActions}>
                    <Button
                      size="sm"
                      variant="ghost"
                      data-autofocus
                      onClick={() => {
                        setConfirming(false)
                        deleteButton.current?.focus()
                      }}
                    >
                      Cancel
                    </Button>
                    <Button
                      size="sm"
                      variant="danger"
                      disabled={remove.isPending}
                      onClick={() =>
                        remove.mutate(note.id, {
                          onSuccess: () => {
                            setConfirming(false)
                            onDeleted()
                          },
                        })
                      }
                    >
                      Delete
                    </Button>
                  </div>
                </div>
              </Popover>
            )}
          </div>
        </div>
      </div>
      <p id={textId} className={cx(styles.noteText, long && !expanded && styles.clamped)}>
        {note.body_markdown}
      </p>
      {long && (
        <Button
          size="sm"
          variant="ghost"
          className={styles.showAll}
          aria-expanded={expanded}
          aria-controls={textId}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? 'Show less' : 'Show all'}
        </Button>
      )}
    </article>
  )
}

interface FormErrors {
  author?: string
  text?: string
}

function check(author: string, text: string): FormErrors {
  const errors: FormErrors = {}
  if (!author) errors.author = 'Write who the notes are from.'
  else if (author.length > MAX_AUTHOR_CHARS) errors.author = `The name can be at most ${MAX_AUTHOR_CHARS} characters.`
  else if (isOwnName(author)) errors.author = "Use the other person's name, not Me or You."
  if (!text.trim()) errors.text = 'Paste the notes or choose a file.'
  else if (text.length > MAX_NOTE_CHARS) errors.text = tooLong(text.length)
  return errors
}

const tooLong = (chars: number) =>
  `The notes can be at most ${count(MAX_NOTE_CHARS)} characters; these have ${count(chars)}.`

interface FormProps {
  title: string
  submitLabel: string
  initial?: OtherNote
  onSave: (input: OtherNoteInput) => Promise<unknown>
  onDone: () => void
}

/** Author and text, pasted or read from a .md or .txt file in the browser; only the local service gets it. */
function NoteForm({ title, submitLabel, initial, onSave, onDone }: FormProps) {
  const [author, setAuthor] = useState(initial?.author ?? '')
  const [text, setText] = useState(initial?.body_markdown ?? '')
  const [errors, setErrors] = useState<FormErrors>({})
  const [saving, setSaving] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const [read, setRead] = useState('')
  const [discarding, setDiscarding] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const cancelAnchor = useRef<HTMLDivElement>(null)
  const cancelButton = useRef<HTMLButtonElement>(null)
  const id = useId()
  const changed = author !== (initial?.author ?? '') || text !== (initial?.body_markdown ?? '')
  // Nothing is saved until "Add notes" or "Save", so leaving with changes asks first.
  const cancel = () => {
    if (changed) setDiscarding(true)
    else onDone()
  }

  const readFile = async (file: File) => {
    setRead('')
    if (!/\.(md|txt)$/i.test(file.name)) {
      setErrors((e) => ({ ...e, text: 'Only .md and .txt files can be added.' }))
      return
    }
    if (file.size > MAX_FILE_BYTES) {
      setErrors((e) => ({ ...e, text: `The notes can be at most ${count(MAX_NOTE_CHARS)} characters; this file is longer.` }))
      return
    }
    let content: string
    try {
      content = await file.text()
    } catch {
      setErrors((e) => ({ ...e, text: 'The file could not be read.' }))
      return
    }
    setText(content)
    setErrors((e) => ({ ...e, text: content.length > MAX_NOTE_CHARS ? tooLong(content.length) : undefined }))
    setRead(`The text of ${file.name} is in the box.`)
  }

  const submit = (event: SubmitEvent) => {
    event.preventDefault()
    const name = author.trim()
    const found = check(name, text)
    setErrors(found)
    if (found.author || found.text) {
      document.getElementById(found.author ? `${id}-author` : `${id}-text`)?.focus()
      return
    }
    setSaving(true)
    setProblem(null)
    onSave({ author: name, body_markdown: text }).then(onDone, (e: unknown) => {
      setSaving(false)
      setProblem(errorText(e))
    })
  }

  const hasFiles = (event: DragEvent) => event.dataTransfer.types.includes('Files')

  return (
    <form
      className={cx(styles.form, dragging && styles.dropping)}
      aria-label={title}
      onSubmit={submit}
      onKeyDown={(e) => {
        if (e.key === 'Escape' && !saving) {
          e.preventDefault()
          cancel()
        }
      }}
      onDragOver={(e) => {
        if (!hasFiles(e)) return
        e.preventDefault()
        setDragging(true)
      }}
      onDragLeave={(e) => {
        const next = e.relatedTarget
        if (!(next instanceof Node) || !e.currentTarget.contains(next)) setDragging(false)
      }}
      onDrop={(e) => {
        if (!hasFiles(e)) return
        e.preventDefault()
        setDragging(false)
        const file = e.dataTransfer.files[0]
        if (file) void readFile(file)
      }}
    >
      <div className={styles.field}>
        <label htmlFor={`${id}-author`} className={styles.fieldLabel}>
          Whose notes
        </label>
        <input
          id={`${id}-author`}
          className={controls.input}
          value={author}
          autoFocus
          aria-invalid={errors.author ? true : undefined}
          aria-describedby={errors.author ? `${id}-author-error` : undefined}
          onChange={(e) => setAuthor(e.target.value)}
        />
        {errors.author && (
          <p id={`${id}-author-error`} className={styles.error}>
            {errors.author}
          </p>
        )}
      </div>
      <div className={styles.field}>
        <label htmlFor={`${id}-text`} className={styles.fieldLabel}>
          Notes
        </label>
        <textarea
          id={`${id}-text`}
          className={cx(controls.textarea, styles.formText)}
          value={text}
          placeholder="Paste the notes here"
          spellCheck
          aria-invalid={errors.text ? true : undefined}
          aria-describedby={`${errors.text ? `${id}-text-error ` : ''}${id}-file-hint`}
          onChange={(e) => setText(e.target.value)}
        />
        {errors.text && (
          <p id={`${id}-text-error`} className={styles.error}>
            {errors.text}
          </p>
        )}
        <div className={styles.fileRow}>
          <Button size="sm" variant="accent" onClick={() => fileInput.current?.click()}>
            or choose a file
          </Button>
          <span id={`${id}-file-hint`} className={styles.muted}>
            A .md or .txt file, or drop one here. It is read on this PC.
          </span>
          <input
            ref={fileInput}
            type="file"
            accept=".md,.txt,text/markdown,text/plain"
            className="visually-hidden"
            tabIndex={-1}
            aria-hidden="true"
            onChange={(e) => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (file) void readFile(file)
            }}
          />
        </div>
      </div>
      {problem && (
        <p className={styles.error} role="alert">
          Not saved: {problem}
        </p>
      )}
      <span className="visually-hidden" role="status">
        {read}
      </span>
      <div className={styles.formActions}>
        <div className={floating.anchor} ref={cancelAnchor}>
          <Button
            ref={cancelButton}
            size="sm"
            variant="ghost"
            aria-haspopup={changed ? 'dialog' : undefined}
            aria-expanded={changed ? discarding : undefined}
            onClick={cancel}
            disabled={saving}
          >
            Cancel
          </Button>
          {discarding && (
            <Popover label="Discard these notes?" anchor={cancelAnchor} trigger={cancelButton} align="end" onClose={() => setDiscarding(false)}>
              <div className={bar.confirm}>
                <p className={bar.confirmTitle}>Discard these notes?</p>
                <p className={bar.confirmText}>What you wrote here is not saved.</p>
                <div className={bar.confirmActions}>
                  <Button
                    size="sm"
                    variant="ghost"
                    data-autofocus
                    onClick={() => {
                      setDiscarding(false)
                      cancelButton.current?.focus()
                    }}
                  >
                    Keep editing
                  </Button>
                  <Button size="sm" variant="danger" onClick={onDone}>
                    Discard
                  </Button>
                </div>
              </div>
            </Popover>
          )}
        </div>
        <Button size="sm" type="submit" variant="primary" disabled={saving}>
          {saving ? 'Saving…' : submitLabel}
        </Button>
      </div>
    </form>
  )
}

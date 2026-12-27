import { useId, useState, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useCreateMeetingType, useDeleteMeetingType, useMeetingTypes, useUpdateTemplate } from '../../api/queries'
import type { Template } from '../../api/types'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { Field } from '../../components/Field'
import { ErrorState, Loading } from '../../components/States'
import controls from '../../styles/controls.module.css'
import { TypeSelect } from '../meetingTypes/TypeSelect'
import styles from './SettingsPage.module.css'
import { TemplateForm } from './TemplateForm'

/** Each meeting type's instructions, one at a time, and the person's own types. */
export function MeetingTypesSettings() {
  const types = useMeetingTypes()
  const [pickedId, setPickedId] = useState<number | null>(null)
  const [adding, setAdding] = useState(false)
  const picked = types.data?.find((t) => t.id === pickedId) ?? types.data?.[0]
  return (
    <section id="types" className={styles.section} aria-labelledby="types-title">
      <h2 id="types-title" className={styles.sectionTitle} tabIndex={-1}>
        Meeting types
      </h2>
      <p className={styles.sectionText}>
        A type decides the sections of the summary. Pick it with the arrow beside New recording, or with Type under a
        meeting&apos;s title. A series remembers its type.
      </p>
      {types.isPending && <Loading label="Loading meeting types" />}
      {types.isError && <ErrorState error={types.error} onRetry={() => void types.refetch()} />}
      {picked && (
        <>
          <div className={styles.typeRow}>
            <TypeSelect ariaLabel="Meeting type" value={picked.id} onChange={setPickedId} />
            <Button onClick={() => setAdding(true)} disabled={adding}>
              New type
            </Button>
          </div>
          {adding && (
            <NewType
              from={picked}
              onCancel={() => setAdding(false)}
              onMade={(id) => {
                setAdding(false)
                setPickedId(id)
              }}
            />
          )}
          {picked.own && <OwnType key={`own-${String(picked.id)}`} type={picked} onDeleted={() => setPickedId(null)} />}
          <TemplateForm key={picked.id} template={picked} label="Instructions" hint={<TypeHint />} warning={missingSections} />
        </>
      )}
    </section>
  )
}

const TypeHint = () => (
  <>
    What the summary engine is told. The meeting&apos;s title, date, length and language, the transcript and your notes are added after it. A
    change applies to the next summary.
  </>
)

/**
 * The decision log and the action items are read from these two sections. All their names are in summary_words.py.
 * "Actions" and "taken" only count in a list or as a heading, since they are ordinary words in English.
 */
function missingSections(prompt: string): string | null {
  const missing = [
    /d[eé]cision|beslut|beslui|besliss|afspra|vedtak|avgjerd|avgjersle|entscheidung|beschl[uü]ss/i.test(prompt) ? null : 'Decisions',
    /action item|action point|aksjonspunkt|tilta[kg]|oppg[aå]ve|gjeremål|åtgärd|uppgift|handlingspunkt|handlingsliste|handling(?:ar|er)|opgave|aufgabe|ma(?:ß|ss)nahme|aktionspunkt|points? d['’]action|plan d['’]action|liste d['’]action|(?:^|[,:*#–-]|\bet)\s*actions\b|t[âa]ches?\b|prochaines étapes|\bacties?\b|actiepunt|actielijst|(?:^|[,:*#–-]|\ben)\s*taken\b|vervolgstap|volgende stappen/im.test(prompt) ? null : 'Action items',
  ].filter((name) => name != null)
  if (missing.length === 0) return null
  return `There is no section called ${missing.join(' or ')} here, so ${missing.length === 1 ? 'that tab stays' : 'those tabs stay'} empty for meetings of this type.`
}

function NewType({ from, onCancel, onMade }: { from: Template; onCancel: () => void; onMade: (id: number) => void }) {
  const create = useCreateMeetingType()
  const [name, setName] = useState('')
  const id = useId()
  const submit = (event: SubmitEvent) => {
    event.preventDefault()
    if (!name.trim() || create.isPending) return
    create.mutate({ name: name.trim(), prompt: from.prompt }, { onSuccess: (made) => onMade(made.id) })
  }
  return (
    <form className={styles.newType} onSubmit={submit}>
      <label htmlFor={id} className={styles.templateName}>
        Name of the new type
      </label>
      <input
        id={id}
        className={controls.input}
        value={name}
        maxLength={50}
        autoFocus
        aria-describedby={`${id}-hint`}
        onChange={(e) => setName(e.target.value)}
      />
      <p id={`${id}-hint`} className={styles.hint}>
        It starts with the instructions of {from.label}, for you to change.
      </p>
      {create.error && (
        <p className={styles.error} role="alert">
          Not added: {errorText(create.error)}
        </p>
      )}
      <div className={styles.formActions}>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button size="sm" type="submit" variant="primary" disabled={!name.trim() || create.isPending}>
          Add type
        </Button>
      </div>
    </form>
  )
}

function OwnType({ type, onDeleted }: { type: Template; onDeleted: () => void }) {
  const [name, setName] = useState(type.name)
  const [confirm, setConfirm] = useState(false)
  const rename = useUpdateTemplate()
  const remove = useDeleteMeetingType()
  const saveName = () => {
    const typed = name.trim()
    if (!typed) setName(type.name)
    else if (typed !== type.name) rename.mutate({ id: type.id, name: typed }, { onError: () => setName(type.name) })
  }
  return (
    <div className={styles.ownType}>
      <Field label="Name">
        {(id) => (
          <input
            id={id}
            className={controls.input}
            value={name}
            maxLength={50}
            onChange={(e) => setName(e.target.value)}
            onBlur={saveName}
            onKeyDown={(e) => {
              if (e.key === 'Enter') e.currentTarget.blur()
            }}
          />
        )}
      </Field>
      <Button icon="trash" size="sm" variant="ghost" onClick={() => setConfirm(true)} aria-label={`Delete the type ${type.name}`}>
        Delete
      </Button>
      {rename.error && (
        <p className={styles.error} role="alert">
          Not renamed: {errorText(rename.error)}
        </p>
      )}
      <Dialog
        open={confirm}
        title={`Delete the type “${type.name}”?`}
        onClose={() => setConfirm(false)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setConfirm(false)} autoFocus>
              Cancel
            </Button>
            <Button variant="danger" disabled={remove.isPending} onClick={() => remove.mutate(type.id, { onSuccess: onDeleted })}>
              Delete type
            </Button>
          </>
        }
      >
        <p>
          Its instructions are gone for good. Summaries already written stay, and its series and coming meetings use General.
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

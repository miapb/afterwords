import { useRef, useState, type ReactNode } from 'react'
import { useUpdateTemplate } from '../../api/queries'
import type { Template } from '../../api/types'
import { Button } from '../../components/Button'
import { useSavedFlash } from '../../lib/useSavedFlash'
import controls from '../../styles/controls.module.css'
import { SavedStatus } from './SavedStatus'
import styles from './SettingsPage.module.css'
import { useTypingSave } from './useTypingSave'

const EMPTY = 'Empty instructions are not saved. The last saved text is still used.'

interface Props {
  template: Template
  label: string
  hint: ReactNode
  /** Something to say about the text as it is typed. */
  warning?: (prompt: string) => string | null
}

/** One template's instructions, saved while typing. */
export function TemplateForm({ template, label, hint, warning }: Props) {
  const [prompt, setPrompt] = useState(template.prompt)
  const promptRef = useRef(prompt)
  const sent = useRef(template.prompt)
  const update = useUpdateTemplate()
  const saved = useSavedFlash()
  const empty = !prompt.trim()
  const problem = empty ? EMPTY : warning?.(prompt)
  const id = `template-${template.id}`

  const typing = useTypingSave(() => {
    const next = promptRef.current
    if (next === sent.current || !next.trim()) return
    const before = sent.current
    sent.current = next
    // A failed save is sent again on the next blur.
    update.mutate({ id: template.id, prompt: next }, { onSuccess: saved.show, onError: () => (sent.current = before) })
  })

  const reset = () =>
    update.mutate(
      { id: template.id, reset: true },
      {
        onSuccess: (result) => {
          promptRef.current = sent.current = result.prompt
          setPrompt(result.prompt)
          saved.show()
        },
      },
    )

  return (
    <div className={styles.template}>
      <div className={styles.templateHead}>
        <label htmlFor={id} className={styles.templateName}>
          {label}
          <span className={styles.templateState}>{template.is_default ? 'Default' : template.has_default ? 'Edited' : 'Your own'}</span>
        </label>
        <SavedStatus saved={saved.visible} error={update.error} />
      </div>
      <p className={styles.hint}>{hint}</p>
      <textarea
        id={id}
        className={controls.textarea}
        value={prompt}
        rows={8}
        maxLength={50_000}
        aria-invalid={empty || undefined}
        aria-describedby={problem ? `${id}-problem` : undefined}
        onChange={(e) => {
          promptRef.current = e.target.value
          setPrompt(e.target.value)
          typing.schedule()
        }}
        onBlur={typing.flush}
      />
      {problem && (
        <p id={`${id}-problem`} className={styles.warning}>
          {problem}
        </p>
      )}
      {template.has_default && !template.is_default && (
        <div className={styles.formActions}>
          <Button size="sm" variant="ghost" onClick={reset} disabled={update.isPending}>
            Reset to default
          </Button>
        </div>
      )}
    </div>
  )
}

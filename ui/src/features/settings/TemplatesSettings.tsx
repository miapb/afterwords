import { useTemplates } from '../../api/queries'
import type { Template } from '../../api/types'
import { ErrorState, Loading } from '../../components/States'
import styles from './SettingsPage.module.css'
import { TemplateForm } from './TemplateForm'

/** A summary's instructions are its meeting type's, under Meeting types. */
type OtherKind = Exclude<Template['kind'], 'summary'>

const KIND_LABEL: Record<OtherKind, string> = {
  combine: 'Compare and combine notes',
  code_insights: 'Code insights',
  ask: 'Questions about a meeting',
  resolve: 'Update combined summary with your choices',
}

const KIND_TEXT: Record<OtherKind, string> = {
  combine:
    'Used when notes are compared and combined. The notes, and the transcript when there is one, are added after it; the answer format is fixed.',
  code_insights:
    'Used when you write code insights. The summary and the code snippets of its strongest matches are added after it; the transcript and your notes are never sent. The answer format is fixed.',
  ask: 'Used when you ask about a meeting. The summary, your notes, the transcript, earlier answers and the question are added after it; the answer format is fixed.',
  resolve:
    'Used when the combined summary is updated with your choices. The combined summary and each disagreement with your choice are added after it; the answer format is fixed.',
}

export function TemplatesSettings() {
  const templates = useTemplates()
  return (
    <section id="templates" className={styles.section} aria-labelledby="templates-title">
      <h2 id="templates-title" className={styles.sectionTitle} tabIndex={-1}>
        Templates
      </h2>
      <p className={styles.sectionText}>The instructions the summary engine gets for everything but the summary, which follows its meeting type. A change applies the next time.</p>
      {templates.isPending && <Loading label="Loading templates" />}
      {templates.isError && <ErrorState error={templates.error} onRetry={() => void templates.refetch()} />}
      {templates.data?.map((t) =>
        t.kind === 'summary' ? null : <TemplateForm key={t.id} template={t} label={KIND_LABEL[t.kind]} hint={KIND_TEXT[t.kind]} />,
      )}
    </section>
  )
}

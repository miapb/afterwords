import { useState } from 'react'
import { errorText } from '../../api/errors'
import { useBatchExport, useExportFolders, useLogseqGraph, useLogseqStatus, useTags } from '../../api/queries'
import type { Settings } from '../../api/types'
import { Button } from '../../components/Button'
import { Field } from '../../components/Field'
import { NotLoaded } from '../../components/NotLoaded'
import { batchRequest, batchResultText, type BatchChoice } from '../../lib/batchExport'
import controls from '../../styles/controls.module.css'
import { ChooseFolder } from './ChooseFolder'
import { SelectField, TextField } from './fields'
import { LogseqDbSettings } from './LogseqDbSettings'
import styles from './SettingsPage.module.css'
import { SettingsSection } from './SettingsSection'

type GraphKind = 'none' | 'db' | 'files'

const GRAPH_KINDS = [
  { value: 'none', label: 'Not used' },
  { value: 'db', label: 'Database graph (new Logseq)' },
  { value: 'files', label: 'Folder of Markdown files (classic Logseq)' },
]

export function ExportSettings({ settings }: { settings: Settings }) {
  const folders = useExportFolders()
  const logseq = useLogseqStatus()
  const graph = useLogseqGraph()
  // null until a kind is picked here: the page then follows what is set up.
  const [picked, setPicked] = useState<GraphKind | null>(null)
  const fallback = folders.data?.default_export_dir
  const problem = folders.data?.logseq_graph_dir ? folders.data.logseq_problem : null
  const vaultProblem = folders.data?.obsidian_vault_dir ? folders.data.obsidian_problem : null
  return (
    <SettingsSection
      id="export"
      title="Export"
      settings={settings}
      keys={['export_dir', 'logseq_graph_dir', 'logseq_content', 'obsidian_vault_dir']}
      description="Where a meeting goes when you send it out of the app."
    >
      {(d) => {
        const kind: GraphKind = picked ?? (d.get('logseq_graph_dir') ? 'files' : logseq.data?.chosen_graph ? 'db' : 'none')
        // One kind at a time: what the other kind had set is cleared, so the meeting menu shows one Logseq row.
        const pick = (next: GraphKind) => {
          setPicked(next)
          if (next !== 'files' && d.get('logseq_graph_dir')) d.choose('logseq_graph_dir', '')
          if (next !== 'db' && logseq.data?.chosen_graph) graph.mutate('')
        }
        return (
          <>
            <h3 className={styles.subTitle}>Markdown and Word files</h3>
            <TextField
              label="Usual folder"
              hint="Saving a file asks where, and starts here."
              placeholder={fallback}
              value={d.get('export_dir')}
              onChange={(v) => d.set('export_dir', v)}
              onBlur={d.commit}
              after={<ChooseFolder start={d.get('export_dir') || (fallback ?? '')} onPick={(v) => d.choose('export_dir', v)} />}
            />
            <h3 className={styles.subTitle}>Logseq</h3>
            <div className={styles.folders}>
              <SelectField
                label="Kind of graph"
                value={kind}
                onChange={(v) => pick(v === 'db' || v === 'files' ? v : 'none')}
                options={GRAPH_KINDS}
              />
              {kind === 'files' && (
                <>
                  <TextField
                    label="Graph folder"
                    hint="The folder with the pages and journals folders in it."
                    value={d.get('logseq_graph_dir')}
                    onChange={(v) => d.set('logseq_graph_dir', v)}
                    onBlur={d.commit}
                    after={<ChooseFolder start={d.get('logseq_graph_dir')} onPick={(v) => d.choose('logseq_graph_dir', v)} />}
                  />
                  {problem && <p className={styles.warning}>{problem}</p>}
                </>
              )}
              {kind === 'db' && <LogseqDbSettings />}
              {kind !== 'none' && (
                <SelectField
                  label="What is sent"
                  value={d.get('logseq_content')}
                  onChange={(v) => d.choose('logseq_content', v === 'executive' || v === 'all' ? v : 'summary')}
                  options={[
                    { value: 'executive', label: 'Executive summary (the first section)' },
                    { value: 'summary', label: 'Full summary' },
                    { value: 'all', label: 'Everything: summary, notes and transcript' },
                  ]}
                />
              )}
            </div>
            <h3 className={styles.subTitle}>Obsidian</h3>
            <TextField
              label="Vault folder"
              hint="Choose your vault. Meetings go to a Meetings folder in it."
              value={d.get('obsidian_vault_dir')}
              onChange={(v) => d.set('obsidian_vault_dir', v)}
              onBlur={d.commit}
              after={<ChooseFolder start={d.get('obsidian_vault_dir')} onPick={(v) => d.choose('obsidian_vault_dir', v)} />}
            />
            {vaultProblem && <p className={styles.warning}>{vaultProblem}</p>}
            <BatchExport logseqProblem={folders.data?.logseq_problem ?? null} />
          </>
        )
      }}
    </SettingsSection>
  )
}

const focusTag = () => document.querySelector<HTMLElement>('[data-batch] select')?.focus()

function BatchExport({ logseqProblem }: { logseqProblem: string | null }) {
  const tags = useTags()
  const batch = useBatchExport()
  const [choice, setChoice] = useState<BatchChoice>({ tagId: null, from: '', to: '', target: 'file' })
  const change = (next: Partial<BatchChoice>) => {
    batch.reset()
    setChoice({ ...choice, ...next })
  }
  const built = batchRequest(choice)
  const blocked = 'problem' in built ? built.problem : choice.target === 'logseq' ? logseqProblem : null
  const touched = choice.tagId != null || choice.from !== '' || choice.to !== ''

  return (
    <div className={styles.batch}>
      <h3 className={styles.subTitle}>Export several meetings</h3>
      {choice.target === 'file' && (
        <p className={styles.hint}>
          Each file holds the summary. Notes, yours and from others, are only used for a meeting that has no summary.
        </p>
      )}
      <NotLoaded what="The tags" query={tags} focusNext={focusTag} />
      <div className={styles.batchFields} data-batch>
        <SelectField
          label="Tag"
          value={choice.tagId == null ? '' : String(choice.tagId)}
          onChange={(v) => change({ tagId: v ? Number(v) : null })}
          options={[{ value: '', label: 'Any tag' }, ...(tags.data ?? []).map((t) => ({ value: String(t.id), label: t.name }))]}
        />
        <DateField label="From" value={choice.from} onChange={(from) => change({ from })} />
        <DateField label="To" value={choice.to} onChange={(to) => change({ to })} />
        <SelectField
          label="Export to"
          value={choice.target}
          onChange={(v) => change({ target: v === 'logseq' ? 'logseq' : 'file' })}
          options={[
            { value: 'file', label: 'Markdown files' },
            { value: 'logseq', label: 'Logseq' },
          ]}
        />
      </div>
      <div className={styles.formActions}>
        <Button
          variant="secondary"
          disabled={blocked != null || batch.isPending}
          onClick={() => {
            if ('request' in built) batch.mutate(built.request)
          }}
        >
          {batch.isPending ? 'Exporting…' : 'Export'}
        </Button>
        <span className={batch.isError ? styles.error : styles.hint} aria-live="polite">
          {batch.isError
            ? `Not exported: ${errorText(batch.error)}`
            : batch.data
              ? batchResultText(batch.data)
              : touched && blocked
                ? blocked.replace(/\.$/, '')
                : ''}
        </span>
      </div>
    </div>
  )
}

function DateField({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return (
    <Field label={label}>
      {(id) => (
        <input id={id} type="date" className={controls.input} value={value} onChange={(e) => onChange(e.target.value)} />
      )}
    </Field>
  )
}

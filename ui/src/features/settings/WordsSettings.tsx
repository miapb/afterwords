import { useRef, useState } from 'react'
import { useReplaceWords, useWords } from '../../api/queries'
import { ErrorState, Loading } from '../../components/States'
import { parseWordList, wordListProblem } from '../../lib/settings'
import { useSavedFlash } from '../../lib/useSavedFlash'
import controls from '../../styles/controls.module.css'
import { SavedStatus } from './SavedStatus'
import styles from './SettingsPage.module.css'
import { useTypingSave } from './useTypingSave'

export function WordsSettings() {
  const words = useWords()
  const replace = useReplaceWords()
  const saved = useSavedFlash()
  return (
    <section id="words" className={styles.section} aria-labelledby="words-title">
      <div className={styles.sectionHead}>
        <h2 id="words-title" className={styles.sectionTitle} tabIndex={-1}>
          Word list
        </h2>
        <SavedStatus saved={saved.visible} error={replace.error} />
      </div>
      <p className={styles.sectionText}>
        Names and terms that help transcription. Keep it short: only the first 75 or so ordinary words are used.
      </p>
      {words.isPending && <Loading label="Loading the word list" />}
      {words.isError && <ErrorState error={words.error} onRetry={() => void words.refetch()} />}
      {words.data && (
        <WordsForm
          initial={words.data.words}
          send={(list, onError) => replace.mutate(list, { onSuccess: saved.show, onError })}
        />
      )}
    </section>
  )
}

function WordsForm({ initial, send }: { initial: string[]; send: (words: string[], onError: () => void) => void }) {
  const [text, setText] = useState(initial.join('\n'))
  const textRef = useRef(text)
  const sent = useRef(initial.join('\n'))
  const parsed = parseWordList(text)
  const problem = wordListProblem(parsed)
  const typing = useTypingSave(() => {
    const list = parseWordList(textRef.current)
    const joined = list.join('\n')
    if (joined === sent.current || wordListProblem(list)) return
    const before = sent.current
    sent.current = joined
    // A failed save is sent again on the next blur.
    send(list, () => (sent.current = before))
  })

  return (
    <div className={styles.form}>
      <label htmlFor="words-input" className="visually-hidden">
        Words, one per line
      </label>
      <textarea
        id="words-input"
        className={controls.textarea}
        value={text}
        rows={6}
        spellCheck={false}
        aria-invalid={problem ? true : undefined}
        aria-describedby={problem ? 'words-problem words-count' : 'words-count'}
        onChange={(e) => {
          textRef.current = e.target.value
          setText(e.target.value)
          typing.schedule()
        }}
        onBlur={typing.flush}
      />
      {problem && (
        <p id="words-problem" className={styles.warning} role="alert">
          {problem}
        </p>
      )}
      <p id="words-count" className={styles.hint}>
        <span className="num">{parsed.length}</span> {parsed.length === 1 ? 'word' : 'words'}, one per line
      </p>
    </div>
  )
}

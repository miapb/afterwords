import { appendFileSync } from 'node:fs'
import { isTitle, judgeSummary, languageOf, type Task } from '../../rig/judge-summary.ts'
import { BOTH, expectWritten } from './limits.ts'
import { expect, keep, recordScene, test, type Meeting } from './record.ts'

/** The languages that a person can choose in Settings. All of them have the same call and the same limits. */
const LANGUAGES = ['no', 'en', 'sv', 'da', 'de', 'fr', 'nl']

/**
 * A model in Ollama on this computer that writes the summary, such as qwen3:14b. Without it the stand-in does, and only
 * the transcript is checked.
 */
const MODEL = process.env.SUMMARY_MODEL
const OLLAMA = { default_engine: 'ollama', ollama_url: 'http://127.0.0.1:11434', ollama_model: MODEL }
const MINUTES = 25
/**
 * How many of the four action items and the three decisions may be missing, and how many items may have the wrong person
 * or nobody. This asks whether the whole way works, not how good the model is: that is measured in quality/summaries/.
 */
const MISSED = { tasks: 2, owners: 1, decisions: 1 }

/** Keeps what the model wrote for the table before a release, and adds it to the page of the run on GitHub. */
function tabulate(language: string, title: string, { tasks, decisions }: ReturnType<typeof judgeSummary>) {
  const share = (things: { found: boolean }[]) => `${things.filter(({ found }) => found).length} of ${things.length}`
  const summary = { language, title, decisions: share(decisions), tasks: share(tasks), owners: tasks.filter(({ right }) => right).length }
  keep({ summary })
  const file = process.env.GITHUB_STEP_SUMMARY
  if (!file) return
  const row = [language, title.replaceAll('|', ' '), summary.decisions, summary.tasks, String(summary.owners)]
  const head = ['Summary in', 'Title', 'Decisions', 'Action items', 'With the right person']
  appendFileSync(file, `\n| ${head.join(' | ')} |\n|${' --- |'.repeat(head.length)}\n| ${row.join(' | ')} |\n`)
}

for (const language of LANGUAGES)
  test(`phone-${language}`, async ({ app, sound }) => {
    if (MODEL) test.setTimeout((MINUTES + 10) * 60_000)
    const result = await recordScene(app, sound, `phone-${language}`, MODEL ? OLLAMA : {}, MODEL ? MINUTES : undefined)
    expectWritten(result, BOTH)
    if (!MODEL) return

    const { meeting, summary } = await app.api<Meeting>('GET', `/meetings/${result.id}`)
    const text = summary?.body_markdown ?? ''
    const tasks = await app.api<Task[]>('GET', `/action-items?meeting_id=${result.id}`)
    const { found } = await app.api<{ found: { text: string }[] }>('GET', `/meetings/${result.id}/decisions`)
    console.log(`Title: ${meeting.title}\n\n${text}`)
    const judged = judgeSummary(tasks, found.map((decision) => decision.text), result.people.own)
    console.log(JSON.stringify(judged))
    tabulate(languageOf(text), meeting.title, judged)
    expect.soft(languageOf(text), 'the language of the summary').toBe(language)
    expect.soft(isTitle(meeting.title, language) ? '' : meeting.title, 'a title that does not fit').toBe('')
    const missing = judged.tasks.filter((task) => !task.found)
    const wrong = judged.tasks.filter((task) => task.found && !task.right)
    const undecided = judged.decisions.filter((decision) => !decision.found)
    expect.soft(missing.length > MISSED.tasks ? missing : [], 'action items that are missing').toEqual([])
    expect.soft(wrong.length > MISSED.owners ? wrong : [], 'action items without the right person').toEqual([])
    expect.soft(undecided.length > MISSED.decisions ? undecided : [], 'decisions that are missing').toEqual([])
  })

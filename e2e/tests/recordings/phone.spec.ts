import { isTitle, judgeSummary, languageOf, type Task } from '../../rig/judge-summary.ts'
import { BOTH, expectWritten } from './limits.ts'
import { expect, recordScene, test, type Meeting } from './record.ts'

/** The languages that a person can choose in Settings. All of them have the same call and the same limits. */
const LANGUAGES = ['no', 'en', 'sv', 'da', 'de']

/**
 * A model in Ollama on this computer that writes the summary, such as qwen3:14b. Without it the stand-in does, and only
 * the transcript is checked.
 */
const MODEL = process.env.SUMMARY_MODEL
const OLLAMA = { default_engine: 'ollama', ollama_url: 'http://127.0.0.1:11434', ollama_model: MODEL }
const MINUTES = 40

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
    expect.soft(languageOf(text), 'the language of the summary').toBe(language)
    expect.soft(isTitle(meeting.title, language) ? '' : meeting.title, 'a title that does not fit').toBe('')
  })

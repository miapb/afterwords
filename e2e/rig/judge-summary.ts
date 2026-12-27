/** What came of the invented call of scenes/phone.json in a summary. The same in every language. */

export interface Task {
  task: string
  owner: string | null
}

/** Words that one of the languages has and the others write in another way or seldom. */
const WORDS: Record<string, string> = {
  en: 'the and of to was will is with for',
  no: 'og ikke av ble er på å at som skal en til',
  da: 'og ikke af blev er på at som skal en til bliver',
  sv: 'och inte av blev är på att som ska en till',
  de: 'und nicht von wurde ist auf zu der die das für',
}

/** The language that most of its words are from. */
export function languageOf(text: string) {
  const words = text.toLowerCase().split(/[^\p{L}]+/u)
  const count = (language: string) => {
    const own = WORDS[language]!.split(' ')
    return words.filter((word) => own.includes(word)).length
  }
  return Object.keys(WORDS).reduce((best, language) => (count(language) > count(best) ? language : best))
}

/** Who took on what in the call. The words are in all the languages, so that a task in a wrong one is found too. */
const TASKS = [
  { what: 'book the school', words: /sk[oou]+l|school|schule/i, person: 'me' },
  { what: 'make the poster and send it', words: /plakat|affisch|poster/i, person: 'me' },
  { what: 'buy the coffee', words: /kaff|coffee/i, person: 'ola' },
  { what: 'bake cakes', words: /kak|kage|cake|kuchen/i, person: 'kari' },
  { what: 'ask the football team', words: /fot(?:ball|boll)|fodbold|football|fußball/i, person: 'kari' },
]
const DECISIONS = [
  { what: 'the first Saturday in March', words: /mars|marts|march|märz/i },
  { what: 'free for children', words: /barn|børn|child|kids|kinder/i },
  { what: 'no music', words: /musi[ck]/i },
]
/** What a title about this call has in it. */
const TITLES: Record<string, RegExp> = { no: /marked/i, en: /market/i, sv: /marknad|loppis/i, da: /marked/i, de: /markt/i }
const ME = ['me', 'i', 'meg', 'jeg', 'mig', 'jag', 'ich', 'mich']

/** A title in this language that says what the call was about, and not the day and the time that a recording starts with. */
export const isTitle = (title: string, language: string) => TITLES[language]!.test(title)

/** `tags` are the names of the people in the transcript. Somebody can also be named as they were in the call. */
export function judgeSummary(tasks: Task[], decisions: string[], tags: Record<string, string | undefined>) {
  const isPerson = (owner: string, person: string) => (person === 'me' ? ME.includes(owner) : owner === person || owner === tags[person]?.toLowerCase())
  const found = TASKS.map(({ what, words, person }) => {
    const item = tasks.find(({ task }) => words.test(task))
    return { what, person, found: item !== undefined, owner: item?.owner ?? null, right: isPerson(item?.owner?.toLowerCase() ?? '', person) }
  })
  return {
    tasks: found,
    more: tasks.filter(({ task }) => !TASKS.some(({ words }) => words.test(task))).map(({ task }) => task),
    decisions: DECISIONS.map(({ what, words }) => ({ what, found: decisions.some((text) => words.test(text)) })),
  }
}

/** What came of the invented call of scenes/phone.json in a summary. The same in every language. */

export interface Task {
  task: string
  owner: string | null
}

/** Words that one of the languages has and the others write in another way or seldom. */
const WORDS: Record<string, string> = {
  en: 'the and of to was will is with for',
  no: 'og ikke av ble er på å at som skal en til hva meg dere etter uke noen igjen inn uten',
  da: 'og ikke af blev er på at som skal en til hvad mig jer efter uge nogen bliver igen ind uden',
  sv: 'och inte av blev är på att som ska en till vad mig er efter vecka någon igen in utan',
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

/**
 * Who took on what in the call. The words are in all the languages, so that a task in a wrong one is found too. An
 * action item counts for the first that fits: the team is asked to carry tables to the school. That Kari can bake cakes
 * is an offer that nobody answers, so it may be there or not.
 */
const TASKS = [
  { what: 'ask the football team to carry the tables', words: /fot(?:ball|boll)|fodbold|football|fußball|bord|table|tisch/i, person: 'kari' },
  { what: 'buy the coffee', words: /kaff[ea]|coffee/i, person: 'ola' },
  { what: 'make the poster and send it', words: /plakat|affisch|poster/i, person: 'me' },
  { what: 'book the school', words: /skol|school|schule/i, person: 'me' },
]
/** What was agreed, and the words that say which way. */
const DECISIONS = [
  { what: 'the first Saturday in March', words: [/mars|marts|march|märz/i, /lørdag|lördag|saturday|samstag|sonnabend/i] },
  { what: 'free for children', words: [/barn|børn|child|kids|kinder/i, /gratis|free|frei|\bfri(?:tt)?\b|kostenlos|kein|nicht|nothing|ingenting|ikke|\binte\b|\bnot\b|\bno\b|uten|utan|uden/i] },
  { what: 'no music', words: [/musi[ck]/i, /ingen|ikke|\binte\b|\bno\b|\bnot\b|without|drop|skip|kein|nicht|ohne|verzicht|weg|uten|utan|uden|dropp|hopp/i] },
]
/** What a title about this call has in it. */
const TITLES: Record<string, RegExp> = { no: /marked/i, en: /market/i, sv: /marknad|loppis/i, da: /marked/i, de: /markt/i }
const ME = ['me', 'i', 'meg', 'jeg', 'mig', 'jag', 'ich', 'mich', 'mir']

/** A title in this language that says what the call was about, and not the day and the time that a recording starts with. */
export const isTitle = (title: string, language: string) => TITLES[language]!.test(title)

/**
 * `tags` are the names of the people in the transcript. Somebody can also be named as they were in the call. A model can
 * write a whole sentence, "Ola buys the coffee" or "The poster is made by me". The app gives that to nobody when it isn't
 * sure, and shows the sentence as it is, so then the sentence has to say who.
 */
export function judgeSummary(tasks: Task[], decisions: string[], tags: Record<string, string | undefined>) {
  const names = (person: string) => (person === 'me' ? ME : [person, tags[person]?.toLowerCase() ?? person])
  const says = (task: string, person: string) => {
    const words = ` ${task.toLowerCase().replace(/[^\p{L}\d]+/gu, ' ')} `
    // "I" is "in" in Swedish, Norwegian and Danish.
    return names(person).some((name) => name !== 'i' && words.includes(` ${name} `))
  }
  const isOf = ({ task, owner }: Task, person: string) => (owner ? names(person).includes(owner.toLowerCase()) : says(task, person))
  const left = [...tasks]
  return {
    tasks: TASKS.map(({ what, words, person }) => {
      const at = left.findIndex(({ task }) => words.test(task))
      const item = at < 0 ? undefined : left.splice(at, 1)[0]
      return { what, found: item !== undefined, owner: item?.owner ?? null, right: item !== undefined && isOf(item, person) }
    }),
    decisions: DECISIONS.map(({ what, words }) => ({ what, found: decisions.some((text) => words.every((word) => word.test(text))) })),
  }
}

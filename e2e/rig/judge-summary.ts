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
  fr: 'et pas est le la les des du une pour avec qui sera nous dans',
  nl: 'het een van niet wordt zijn voor met naar dat ook geen we ik',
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
  { what: 'ask the football team to carry the tables', words: /fot(?:ball|boll)|fodbold|foot|fußball|voetbal|bord|table|tisch|tafel/i, person: 'kari' },
  // Not the cakes for the café: German and French have the same word for that as for the coffee, or nearly.
  { what: 'buy the coffee', words: /^(?!.*(?:cake|kak(?:e|or|a)|\bbak|kage|\bbage|backen|kuchen|gebäck|torte|gâteau|pâtiss|gebak|taart)).*(?:kaff[ea]|coffee|koffie|(?:ach[eè]t|achat|prévoi|apport|command|procur).*café)/i, person: 'ola' },
  { what: 'make the poster and send it', words: /plakat|affis?ch|poster/i, person: 'me' },
  { what: 'book the school', words: /skol|school|schule|école/i, person: 'me' },
]
const PEOPLE = ['me', 'kari', 'ola']
/** What was agreed, and the words that say which way. */
const DECISIONS = [
  { what: 'the first Saturday in March', words: [/mars|marts|march(?!é)|märz|maart/i, /lørdag|lördag|saturday|samstag|sonnabend|samedi|zaterdag/i] },
  { what: 'free for children', words: [/barn|børn|child|kids|kinder|enfant/i, /gratis|gratuit|libre|\bvrije?\b|free|frei|\bfri(?:tt?)?\b|kostenlos|^(?=.*(?:betal|pa[iy]|zahl|eintritt|inngang|indgang|inträde|entr[éey]|adgang|toegang))(?=.*(?:slipp|kein|nicht|nothing|ing[ae]n|inget|intet|ikke|\binte\b|\bnot\b|\bno\b|n['’]t\b|without|\buten|\butan|\buden|\brien\b|\bpas\b|sans|niets?\b|geen))/i] },
  { what: 'no music', words: [/musi[ckq]|muziek/i, /ingen|ikke|\binte\b|\bno\b|\bnot\b|without|drop|skip|kein|nicht|ohne|verzicht|\bweg|\buten|\butan|\buden|dropp|hopp|\bpas\b|sans|aucune|abandon|renonc|laiss.*(?:tomber|côté)|annul|supprim|omis|omett|geen|niet|zonder|over(?:ge)?sla|over te slaan|\bsla.* over\b|schrap|verval|achterwege/i] },
]
/** What a title about this call has in it. */
const TITLES: Record<string, RegExp> = { no: /marked/i, en: /market/i, sv: /marknad|loppis/i, da: /marked/i, de: /markt/i, fr: /brocante|marché/i, nl: /markt/i }
const ME = ['me', 'i', 'meg', 'jeg', 'mig', 'jag', 'ich', 'mich', 'mir', 'moi', 'je', 'ik', 'mij']
/** "I" alone is "in" in Swedish, Norwegian and Danish. */
const SAYS_ME = "me|meg|jeg|mig|jag|ich|mich|mir|i['’]ll|i will|moi|je|j['’]\\p{L}+|ik|mij"

/** A title in this language that says what the call was about, and not the day and the time that a recording starts with. */
export const isTitle = (title: string, language: string) => TITLES[language]!.test(title)

/**
 * `tags` are the names of the people in the transcript. Somebody can also be named as they were in the call. A model can
 * write a whole sentence, "Ola buys the coffee" or "The poster is made by me". The app gives that to nobody when it isn't
 * sure, and shows the sentence as it is, so then the first person in the sentence counts. A name after a dash does not:
 * the app should have read "Buy the coffee - Ola - Thursday".
 */
export function judgeSummary(tasks: Task[], decisions: string[], tags: Record<string, string | undefined>) {
  const named = (person: string) => [person, tags[person]?.toLowerCase() ?? person]
  const at = (task: string, person: string) => {
    const names = person === 'me' ? SAYS_ME : named(person).join('|')
    const place = task.split(/\s[-–—|]\s|\(/)[0]!.search(new RegExp(`(?<![\\p{L}\\d])(?:${names})(?![\\p{L}\\d])`, 'iu'))
    return place < 0 ? Infinity : place
  }
  const isOf = ({ task, owner }: Task, person: string) => {
    if (owner) return (person === 'me' ? ME : named(person)).includes(owner.toLowerCase())
    return at(task, person) < Math.min(...PEOPLE.filter((other) => other !== person).map((other) => at(task, other)))
  }
  const left = [...tasks]
  return {
    tasks: TASKS.map(({ what, words, person }) => {
      const place = left.findIndex(({ task }) => words.test(task))
      const item = place < 0 ? undefined : left.splice(place, 1)[0]
      return { what, found: item !== undefined, owner: item?.owner ?? null, right: item !== undefined && isOf(item, person) }
    }),
    decisions: DECISIONS.map(({ what, words }) => ({ what, found: decisions.some((text) => words.every((word) => word.test(text))) })),
  }
}
